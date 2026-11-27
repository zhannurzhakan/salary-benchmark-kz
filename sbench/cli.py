from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from pathlib import Path

from . import config, db, report
from .stats import group_summary


def _con(cfg, demo=False):
    p = config.ROOT / "data" / "demo.db" if demo else config.db_path(cfg)
    return db.connect(p)


def _pool_db(a) -> Path:
    p = Path(a.pool_db) if getattr(a, "pool_db", None) else config.ROOT / "data" / "pool.db"
    return p if p.is_absolute() else Path.cwd() / p


def _pool_cmd(a, cfg):
    """Participant pool + platform commands. They use their OWN database (data/pool.db) so participant data never
    shares a file with the public vacancy / official-statistics database."""
    from datetime import date
    if a.cmd == "pool-template":
        from .pool import template
        Path(a.out).write_text(template.template_csv(), encoding="utf-8")
        print(f"Шаблон: {a.out}")
        return
    pdb = _pool_db(a)
    con = db.connect(pdb)
    from .web import auth
    from .web.schema import ensure
    ensure(con)
    try:
        os.chmod(pdb, 0o600)                                   # salaries + BIN: owner-only
    except OSError:
        pass
    if a.cmd == "serve":
        _attach_official(con, cfg)
        con.close()
        from .web.server import serve
        serve(cfg, pdb, a.host, a.port, a.behind_proxy)
    elif a.cmd == "admin-create":
        import getpass
        pw = getpass.getpass("Пароль администратора (не короче 12 символов): ")
        if pw != getpass.getpass("Повторите пароль: "):
            raise SystemExit("Пароли не совпадают")
        try:
            uid = auth.create_admin(con, cfg, a.email, pw)
        except ValueError as e:
            raise SystemExit(str(e))
        print(f"Администратор создан (id {uid})")
    elif a.cmd == "invite":
        code = auth.create_invite(con, cfg, None, a.email, a.org_label)
        print(f"Ссылка-приглашение (показывается один раз): <адрес сервиса>/register?code={code}")
    elif a.cmd == "pool-org-add":
        from .pool import orgs
        print("Организация создана:", orgs.create_org(con, code=a.code, industry=a.industry, region=a.region, size_band=a.size, status="approved"))
    elif a.cmd == "pool-import":
        from .pool import ingest
        gross = True if a.gross else False if a.net else None
        res = ingest.import_file(cfg, con, a.org, a.file, date.fromisoformat(a.effective), gross)
        for w in res["warnings"][:20]:
            print(f"  предупреждение, строка {w['row']}: {w['msg']}")
        if not res["ok"]:
            for e in res["errors"][:50]:
                print(f"  ОШИБКА, строка {e['row']}: {e['msg']}")
            raise SystemExit("Файл не принят, ничего не сохранено")
        print(f"Загружено строк: {res['n_rows']}; роли: {res['by_status']}")
    elif a.cmd == "pool-aggregate":
        from .pool import aggregate, report
        _attach_official(con, cfg)
        cells = aggregate.aggregate(con, cfg)
        pub = report.write_aggregates(cells, a.out, a.json)
        print(f"Опубликовано ячеек: {len(pub)} из {len(cells)} (остальные скрыты: меньше {cfg['pool']['min_orgs']} организаций) → {a.out}")
    elif a.cmd == "pool-report":
        from .pool import report
        _attach_official(con, cfg)
        rows = report.org_report(con, cfg, a.org)
        text = report.report_csv(rows)
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
            print(f"Отчёт: {a.out} ({len(rows)} позиций)")
        else:
            print(text)


def _attach_official(con, cfg):
    """Copy the public official-statistics tables into the pool DB (read-only reference data), if present."""
    src = config.db_path(cfg)
    if not src.exists():
        return
    try:
        con.execute("ATTACH DATABASE ? AS real", (str(src),))
        con.execute("DELETE FROM official_wages")
        con.execute("INSERT OR IGNORE INTO official_wages (source,dataset,year,quarter,profession,category,role,industry,region,metric,value,released,url) "
                    "SELECT source,dataset,year,quarter,profession,category,role,industry,region,metric,value,released,url FROM real.official_wages")
        con.commit()
        con.execute("DETACH DATABASE real")
    except sqlite3.Error as e:
        print(f"Официальные данные не подключены: {e}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="sbench", description="Бенчмарк заработных плат и C&B (Казахстан)")
    ap.add_argument("--config", help="путь к config.json")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("collect", help="собрать вакансии из источника")
    c.add_argument("source", choices=["hh", "qsamruk", "stat", "all"])
    c.add_argument("--days", type=int, help="hh: глубина в днях (по умолчанию из config)")
    c.add_argument("--roles", help="hh: список id профролей через запятую (по умолчанию все)")

    i = sub.add_parser("import-csv", help="импорт CSV (enbek.kz-выгрузка, обзоры PwC/EY/WTW, свои данные)")
    i.add_argument("file")
    i.add_argument("--source", default="csv")

    b = sub.add_parser("build", help="собрать HTML-дашборд")
    b.add_argument("-o", "--out", default=str(config.ROOT / "output" / "dashboard.html"))
    b.add_argument("--pool", action="store_true", help="добавить в дашборд опубликованные агрегаты пула участников (≥ min_orgs организаций)")
    b.add_argument("--pool-db", help="БД платформы (по умолчанию data/pool.db)")
    sub.add_parser("demo", help="сгенерировать СИНТЕТИЧЕСКИЕ демо-данные и демо-дашборд")
    sub.add_parser("stats", help="краткая сводка по базе")
    e = sub.add_parser("export", help="выгрузить сводку по профессиям в CSV")
    e.add_argument("-o", "--out", default=str(config.ROOT / "output" / "summary.csv"))

    fx = sub.add_parser("fx", help="обновить курсы валют из открытого API Нацбанка РК (без ключа)")
    fx.add_argument("--date", help="YYYY-MM-DD (по умолчанию сегодня)")

    # ---- participant pool + platform
    s = sub.add_parser("serve", help="запустить платформу участников (регистрация по приглашению, загрузка, отчёт)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)
    s.add_argument("--behind-proxy", action="store_true", help="сервис за HTTPS-прокси: Secure-cookie, HSTS, X-Forwarded-For")
    s.add_argument("--pool-db", help="путь к БД платформы (по умолчанию data/pool.db)")
    ad = sub.add_parser("admin-create", help="создать администратора платформы (пароль запрашивается)")
    ad.add_argument("email")
    ad.add_argument("--pool-db")
    iv = sub.add_parser("invite", help="создать приглашение для организации")
    iv.add_argument("--org-label", default="")
    iv.add_argument("--email", default="")
    iv.add_argument("--pool-db")
    pt = sub.add_parser("pool-template", help="записать шаблон файла для участников")
    pt.add_argument("-o", "--out", default="template.csv")
    po = sub.add_parser("pool-org-add", help="завести организацию (одобренную) для ручного импорта")
    po.add_argument("code")
    po.add_argument("--industry", required=True)
    po.add_argument("--region", required=True)
    po.add_argument("--size", required=True, help="1–50 | 51–250 | 251–1000 | более 1000")
    po.add_argument("--pool-db")
    pi = sub.add_parser("pool-import", help="загрузить файл участника (CSV/XLSX) от имени организации")
    pi.add_argument("file")
    pi.add_argument("--org", required=True)
    pi.add_argument("--effective", required=True, help="YYYY-MM-DD, дата актуальности данных")
    g = pi.add_mutually_exclusive_group()
    g.add_argument("--gross", action="store_true", help="все суммы gross")
    g.add_argument("--net", action="store_true", help="все суммы net")
    pi.add_argument("--pool-db")
    pa = sub.add_parser("pool-aggregate", help="рассчитать агрегаты пула (публикуются только ячейки с ≥ min_orgs организаций)")
    pa.add_argument("-o", "--out", default=str(config.ROOT / "output" / "pool_aggregates.csv"))
    pa.add_argument("--json")
    pa.add_argument("--pool-db")
    pr = sub.add_parser("pool-report", help="личный отчёт организации против пула и официальных данных")
    pr.add_argument("--org", required=True)
    pr.add_argument("-o", "--out")
    pr.add_argument("--pool-db")

    a = ap.parse_args(argv)
    cfg = config.load(a.config)
    if a.cmd in ("serve", "admin-create", "invite", "pool-org-add", "pool-import", "pool-aggregate", "pool-report", "pool-template"):
        return _pool_cmd(a, cfg)

    if a.cmd == "fx":
        from datetime import date
        from .sources import fx as fxmod
        data = fxmod.fetch(cfg, date.fromisoformat(a.date) if a.date else None)
        print(f"Курсы Нацбанка на {data['date']}: " + ", ".join(f"{k} {v}" for k, v in data["rates"].items()) + f" → {fxmod.save(data)}")
    elif a.cmd == "collect":
        con = _con(cfg)
        f = s = 0
        if a.source in ("stat", "all"):
            from .sources import stat_gov
            n = stat_gov.collect(cfg, con, min_year=cfg.get("stat", {}).get("min_year", 2022))
            f, s = f + n, s + n
        if a.source in ("qsamruk", "all"):
            from .sources import qsamruk
            x, y = qsamruk.collect(cfg, con)
            f, s = f + x, s + y
        if a.source == "hh" or (a.source == "all" and (os.environ.get("HH_ACCESS_TOKEN") or os.environ.get("HH_CLIENT_ID"))):
            from .sources import hh
            x, y = hh.collect(cfg, con, days=a.days, role_ids=a.roles.split(",") if a.roles else None)
            f, s = f + x, s + y
        print(f"Готово: получено {f}, новых записей {s}")
    elif a.cmd == "import-csv":
        from .sources.csv_import import import_csv
        f, s = import_csv(cfg, _con(cfg), a.file, source=a.source)
        print(f"Готово: строк {f}, новых записей {s}")
    elif a.cmd == "build":
        cells = None
        if a.pool:
            from .pool import aggregate, report as pool_report
            pdb = _pool_db(a)
            if not pdb.exists():
                raise SystemExit(f"БД пула не найдена: {pdb}")
            pcon = db.connect(pdb)
            _attach_official(pcon, cfg)
            allc = aggregate.aggregate(pcon, cfg)
            cells = pool_report.public_cells(allc)
            print(f"Пул: опубликовано ячеек {len(cells)} из {len(allc)}")
        out = report.build(cfg, _con(cfg), a.out, pool=cells)
        print(f"Дашборд: {out}" + (" (с агрегатами пула: файл содержит данные участников в обезличенном виде — передавайте только тем, кому они доступны)" if cells is not None else ""))
    elif a.cmd == "demo":
        from . import demo
        p = config.ROOT / "data" / "demo.db"
        if p.exists():
            p.unlink()
        con = db.connect(p)
        demo.generate(cfg, con)
        k = demo.copy_official(con, config.db_path(cfg))
        print(f"Официальная статистика (реальная) скопирована в демо: {k} значений" if k else "Официальных данных нет — сначала: python3 -m sbench collect stat")
        out = report.build(cfg, con, str(config.ROOT / "output" / "dashboard_demo.html"), demo=True)
        print(f"Демо-дашборд (синтетические данные!): {out}")
    elif a.cmd == "stats":
        con = _con(cfg)
        rows = [dict(r) for r in con.execute("SELECT * FROM observations")]
        print(f"Наблюдений: {len(rows)}")
        for k in ("source", "category", "region"):
            print(f"\nпо {k}:")
            for name, s in list(group_summary(rows, k, cfg["min_sample"]).items())[:12]:
                med = f"{s['median']:,.0f}".replace(",", " ") if s.get("median") else "—"
                print(f"  {name:45s} n={s['n']:5d}  медиана={med}")
    elif a.cmd == "export":
        con = _con(cfg)
        rows = [dict(r) for r in con.execute("SELECT * FROM observations")]
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        with open(a.out, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(["category", "n", "min", "p10", "p25", "median", "p75", "p90", "max"])
            for k, s in group_summary(rows, "category", cfg["min_sample"]).items():
                if s["n"]:
                    w.writerow([k, s["n"]] + [round(s.get(x) or 0) for x in
                                              ("min", "p10", "p25", "median", "p75", "p90", "max")])
        print(f"Выгружено: {a.out}")


if __name__ == "__main__":
    main()
