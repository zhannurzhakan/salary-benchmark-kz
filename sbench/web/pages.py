"""Server-rendered HTML (no JavaScript, no inline styles: compatible with a strict Content-Security-Policy).
Every dynamic value goes through E() (HTML-escaped)."""
from __future__ import annotations

import html

from ..pool.orgs import SIZE_BANDS

CSS = """
:root{--ink:#1f2933;--mute:#6b7785;--line:#dde2e8;--bg:#f6f8fa;--card:#fff;--acc:#1b5fd1;--ok:#17803d;--warn:#a15c00;--bad:#b42318}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--ink);background:var(--bg)}
header{background:#fff;border-bottom:1px solid var(--line);padding:10px 20px;display:flex;gap:16px;align-items:center;flex-wrap:wrap}
header b{font-size:16px}nav{display:flex;gap:14px;flex-wrap:wrap;flex:1}nav a{color:var(--acc);text-decoration:none}nav a:hover{text-decoration:underline}
main{max-width:1100px;margin:20px auto;padding:0 16px}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px 18px;margin-bottom:16px}
h1{font-size:22px;margin:0 0 12px}h2{font-size:17px;margin:0 0 10px}.note{color:var(--mute);font-size:13px}
table{border-collapse:collapse;width:100%;font-size:14px}th,td{padding:6px 8px;border-bottom:1px solid var(--line);text-align:right;vertical-align:top}
th{background:#fafbfc;font-weight:600;position:sticky;top:0}th.l,td.l{text-align:left}.tw{overflow:auto;max-height:560px}
label{display:block;font-weight:600;margin:10px 0 4px}input,select,textarea{font:inherit;padding:7px 9px;border:1px solid #c4cbd3;border-radius:6px;width:100%;max-width:420px;background:#fff}
input[type=checkbox]{width:auto;margin-right:6px}input[type=file]{max-width:100%}
button,.btn{font:inherit;padding:7px 14px;border-radius:6px;border:1px solid var(--acc);background:var(--acc);color:#fff;cursor:pointer;text-decoration:none;display:inline-block}
button.sec{background:#fff;color:var(--acc)}button.bad{background:#fff;color:var(--bad);border-color:var(--bad)}form.inline{display:inline}
.ok{color:var(--ok)}.warn{color:var(--warn)}.bad{color:var(--bad)}.box{padding:10px 12px;border-radius:6px;margin-bottom:12px}
.box.ok{background:#e9f7ee;border:1px solid #b7e0c4}.box.bad{background:#fdecea;border:1px solid #f3b9b3}.box.warn{background:#fff6e5;border:1px solid #f1d6a0}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;background:#eef1f5}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px}
.kpi{background:#fafbfc;border:1px solid var(--line);border-radius:8px;padding:10px 12px}.kpi .v{font-size:22px;font-weight:650}.kpi .l{color:var(--mute);font-size:13px}
code{background:#eef1f5;padding:1px 5px;border-radius:4px;word-break:break-all}
.mt{margin-top:18px}.sm{font-size:15px}.nb{font-weight:400}
"""


def E(v) -> str:
    return html.escape("" if v is None else str(v), quote=True)


def fmt(n) -> str:
    return "—" if n is None else f"{round(n):,}".replace(",", " ")


def layout(title: str, body: str, user=None, msg: tuple | None = None) -> str:
    nav = ""
    if user and user.get("role") == "admin":
        nav = ('<a href="/admin/orgs">Организации</a><a href="/admin/invites">Приглашения</a>'
               '<a href="/admin/submissions">Загрузки</a><a href="/admin/health">Пул</a><a href="/market">Рынок</a>')
    elif user and user.get("status") == "approved":
        nav = ('<a href="/">Кабинет</a><a href="/upload">Загрузка</a><a href="/mapping">Маппинг</a>'
               '<a href="/report">Мой отчёт</a><a href="/market">Рынок</a>')
    logout = (f'<form class="inline" method="post" action="/logout"><input type="hidden" name="csrf" value="{E(user["csrf"])}">'
              f'<button class="sec" type="submit">Выйти ({E(user["email"])})</button></form>') if user else ""
    flash = f'<div class="box {msg[0]}">{E(msg[1])}</div>' if msg else ""
    return (f'<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{E(title)} — Обмен зарплатными данными</title><link rel="stylesheet" href="/static/app.css"></head><body>'
            f'<header><b>Обмен зарплатными данными</b><nav>{nav}</nav>{logout}</header><main>{flash}{body}</main></body></html>')


def _csrf(user) -> str:
    return f'<input type="hidden" name="csrf" value="{E(user["csrf"])}">'


def error_page(code: int, text: str, user=None) -> str:
    return layout(f"Ошибка {code}", f'<div class="card"><h1>{code}</h1><p>{E(text)}</p><p><a href="/">На главную</a></p></div>', user)


# ------------------------------------------------------------------ public
def login_page(error=None, email="") -> str:
    err = f'<div class="box bad">{E(error)}</div>' if error else ""
    return layout("Вход", f'<div class="card"><h1>Вход</h1>{err}<form method="post" action="/login">'
                  f'<label>Почта</label><input name="email" type="email" value="{E(email)}" required autocomplete="username">'
                  f'<label>Пароль</label><input name="password" type="password" required autocomplete="current-password">'
                  f'<p><button type="submit">Войти</button></p></form>'
                  f'<p class="note">Регистрация — только по приглашению администратора. <a href="/terms">Условия участия</a></p></div>')


def register_page(code: str, valid: bool, error=None, v=None, industries=(), regions=()) -> str:
    v = v or {}
    if not valid:
        return layout("Регистрация", '<div class="card"><h1>Регистрация</h1><div class="box bad">Приглашение недействительно или просрочено. '
                      'Запросите новое у администратора.</div></div>')
    err = f'<div class="box bad">{E(error)}</div>' if error else ""
    opt = lambda items, cur: "".join(f'<option{" selected" if x == cur else ""}>{E(x)}</option>' for x in items)
    return layout("Регистрация", f"""<div class="card"><h1>Регистрация организации</h1>{err}
<form method="post" action="/register"><input type="hidden" name="code" value="{E(code)}">
<label>Рабочая почта</label><input name="email" type="email" value="{E(v.get('email'))}" required autocomplete="username">
<label>Пароль (не короче 12 символов)</label><input name="password" type="password" required autocomplete="new-password">
<h2 class="mt">Организация</h2><p class="note">Название и БИН видит только администратор и нигде не публикует: в данных организация обозначается обезличенным кодом.</p>
<label>Название организации</label><input name="legal_name" value="{E(v.get('legal_name'))}" required>
<label>БИН (12 цифр)</label><input name="bin" value="{E(v.get('bin'))}" required inputmode="numeric">
<label>Контактное лицо / телефон</label><input name="contact" value="{E(v.get('contact'))}">
<label>Отрасль</label><select name="industry">{opt(industries, v.get('industry'))}</select>
<label>Регион</label><select name="region">{opt(regions, v.get('region'))}</select>
<label>Численность персонала</label><select name="size_band">{opt(SIZE_BANDS, v.get('size_band'))}</select>
<p><label class="nb"><input type="checkbox" name="consent" value="1"> Я согласен с <a href="/terms">условиями участия</a>: данные используются только в обезличенном агрегированном виде</label></p>
<button type="submit">Отправить заявку</button></form></div>""")


def registered_page() -> str:
    return layout("Заявка отправлена", '<div class="card"><h1>Заявка отправлена</h1><p>Администратор проверит данные организации и одобрит доступ. '
                  'После этого войдите под своей почтой.</p><p><a class="btn" href="/login">Войти</a></p></div>')


def terms_page() -> str:
    return layout("Условия участия", """<div class="card"><h1>Условия участия</h1>
<div class="box warn"><b>Черновик-заглушка.</b> Юридический текст (условия, согласие на обработку данных, политика хранения) должен подготовить юрист
до подключения реальных участников.</div>
<ul><li>Организация загружает обезличенные данные о должностях, окладах и вилках; ФИО сотрудников не принимаются.</li>
<li>Публикуются только агрегаты: показатель выводится при данных не менее чем от 5 организаций; значения отдельных организаций не раскрываются.</li>
<li>Доступ к рыночным данным открывается после загрузки собственных данных не старше 12 месяцев.</li>
<li>Администратор может отозвать загрузку или приостановить доступ.</li></ul></div>""")


# ------------------------------------------------------------------ participant
def pending_page(user) -> str:
    return layout("Ожидание одобрения", '<div class="card"><h1>Ожидание одобрения</h1><p>Ваша заявка на рассмотрении у администратора. '
                  'Загрузка данных станет доступна после одобрения.</p></div>', user)


def dashboard(user, org, subs, pending_n, gtg_ok, months) -> str:
    rows = "".join(f'<tr><td class="l">{E(s["filename"])}</td><td>{E(s["effective_date"])}</td><td>{s["n_rows"]}</td>'
                   f'<td>{E(s["uploaded_at"][:10])}</td><td class="l">{"активна" if s["status"] == "active" else "отозвана"}</td></tr>' for s in subs)
    gtg = ('<div class="box ok">Рыночные данные и отчёт доступны.</div>' if gtg_ok else
           f'<div class="box warn">Рыночные данные откроются после загрузки ваших данных (не старше {months} мес.). <a href="/upload">Загрузить</a></div>')
    pend = f'<div class="box warn">Должностей, ожидающих подтверждения роли: <b>{pending_n}</b>. <a href="/mapping">Подтвердить</a></div>' if pending_n else ""
    return layout("Кабинет", f"""<div class="card"><h1>Кабинет</h1><div class="grid">
<div class="kpi"><div class="l">Ваш код в пуле</div><div class="v">{E(org['code'])}</div></div>
<div class="kpi"><div class="l">Отрасль</div><div class="v sm">{E(org['industry'])}</div></div>
<div class="kpi"><div class="l">Регион</div><div class="v sm">{E(org['region'])}</div></div></div></div>{gtg}{pend}
<div class="card"><h2>Ваши загрузки</h2>{'<div class="tw"><table><thead><tr><th class="l">Файл</th><th>Актуальность</th><th>Строк</th><th>Загружен</th><th class="l">Статус</th></tr></thead><tbody>' + rows + '</tbody></table></div>' if rows else '<p class="note">Пока нет загрузок.</p>'}
<p><a class="btn" href="/upload">Загрузить данные</a> <a class="btn sec" href="/template.csv">Скачать шаблон</a></p></div>""", user)


def _issues(items, limit=100) -> str:
    rows = "".join(f'<tr><td>{E(i["row"]) if i["row"] else "—"}</td><td class="l">{E(i["field"])}</td><td class="l">{E(i["msg"])}</td></tr>' for i in items[:limit])
    more = f'<p class="note">… и ещё {len(items) - limit}</p>' if len(items) > limit else ""
    return f'<div class="tw"><table><thead><tr><th>Строка</th><th class="l">Поле</th><th class="l">Сообщение</th></tr></thead><tbody>{rows}</tbody></table></div>{more}'


def upload_page(user, result=None, error=None, today="") -> str:
    out = ""
    if error:
        out = f'<div class="box bad">{E(error)}</div>'
    elif result and result["ok"]:
        bs = result["by_status"]
        need = bs.get("review", 0) + bs.get("unmapped", 0)
        out = (f'<div class="box ok"><b>Загружено строк: {result["n_rows"]}.</b> Распознано автоматически: {bs.get("auto", 0) + bs.get("confirmed", 0)}, '
               f'требуют подтверждения роли: {need}.' + (' <a href="/mapping">Подтвердить роли</a>' if need else "") + '</div>')
        if result["warnings"]:
            out += f'<div class="box warn"><b>Предупреждения ({len(result["warnings"])}):</b></div>' + _issues(result["warnings"])
    elif result:
        out = ('<div class="box bad"><b>Файл не принят: ничего не сохранено.</b> Исправьте ошибки и загрузите снова.</div>' + _issues(result["errors"]))
    return layout("Загрузка", f"""<div class="card"><h1>Загрузка данных</h1>{out}
<p class="note">Принимаются CSV и XLSX по <a href="/template.csv">шаблону</a>: должность, численность, оклад и/или вилка (min–max). Достаточно либо оклада, либо вилки.
Суммы — в тенге за месяц. ФИО сотрудников не загружайте.</p>
<form method="post" action="/upload" enctype="multipart/form-data">{_csrf(user)}
<label>Файл (CSV или XLSX)</label><input type="file" name="file" accept=".csv,.xlsx,text/csv" required>
<label>Дата актуальности данных</label><input type="date" name="effective" value="{E(today)}" required>
<label>Суммы в файле</label><select name="gross"><option value="auto">как указано в колонке gross</option><option value="gross">все суммы gross (до налогов)</option><option value="net">все суммы net (на руки)</option></select>
<p><button type="submit">Проверить и загрузить</button></p></form></div>""", user)


def mapping_page(user, items, roles, msg=None) -> str:
    if not items:
        return layout("Роли", '<div class="card"><h1>Подтверждение ролей</h1><p>Все должности распознаны.</p></div>', user, msg)
    rows = []
    for i, it in enumerate(items):
        cands = "".join(f'<option value="{E(c["role"])}">{E(c["role"])} ({c["score"]:.2f})</option>' for c in it["candidates"])
        others = "".join(f'<option value="{E(r)}">{E(r)}</option>' for r in roles)
        rows.append(f'<tr><td class="l">{E(it["sample"])}<input type="hidden" name="title_{i}" value="{E(it["title_norm"])}"></td><td>{it["people"]}</td>'
                    f'<td class="l"><select name="role_{i}"><option value="">— пока не выбирать —</option>'
                    f'<optgroup label="Предложения">{cands}</optgroup><optgroup label="Все роли">{others}</optgroup></select></td></tr>')
    return layout("Роли", f"""<div class="card"><h1>Подтверждение ролей</h1>
<p class="note">Выберите роль в едином классификаторе для каждой должности. Выбор запоминается и применяется к следующим загрузкам. Пока роль не подтверждена,
должность не попадает в рыночные расчёты.</p><form method="post" action="/mapping">{_csrf(user)}
<div class="tw"><table><thead><tr><th class="l">Ваша должность</th><th>Чел.</th><th class="l">Роль</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>
<p><button type="submit">Сохранить</button></p></form></div>""", user, msg)


def report_page(user, rows) -> str:
    if not rows:
        body = '<p class="note">Нет данных: загрузите файл.</p>'
    else:
        tr = "".join(
            f'<tr><td class="l">{E(r["title"])}</td><td class="l">{E(r["role"] or "не определена")}</td><td>{r["headcount"]}</td><td>{fmt(r["salary"])}</td>'
            f'<td>{fmt(r["range_min"])}–{fmt(r["range_max"]) if r["range_max"] else "—"}</td><td class="l">{fmt(r["market_p50"]) if r["market_p50"] else "н/д"}'
            f'<div class="note">{E(r["market_source"] or "")}</div></td><td>{fmt(r["official"]) if r["official"] else "—"}</td>'
            f'<td>{E(r["cr_market"] if r["cr_market"] is not None else "—")}</td><td>{E(r["cr_official"] if r["cr_official"] is not None else "—")}</td>'
            f'<td>{E(round(r["position_in_range"] * 100)) + "%" if r["position_in_range"] is not None else "—"}</td></tr>' for r in rows)
        body = (f'<div class="tw"><table><thead><tr><th class="l">Должность</th><th class="l">Роль</th><th>Чел.</th><th>Оклад</th><th>Ваша вилка</th>'
                f'<th class="l">Рынок P50</th><th>Офиц. (средняя)</th><th>CR к рынку</th><th>CR к офиц.</th><th>В вилке</th></tr></thead><tbody>{tr}</tbody></table></div>'
                '<p><a class="btn sec" href="/report.csv">Скачать CSV</a></p>')
    return layout("Мой отчёт", f'<div class="card"><h1>Мой отчёт</h1><p class="note">CR (compa-ratio) = оклад ÷ рыночная точка. Рынок показан только там, где данные пула '
                  f'опубликованы (не менее 5 организаций). Официальная цифра — средняя начисленная зарплата Бюро нацстатистики (с премиями), не медиана; '
                  f'используйте как грубый ориентир.</p>{body}</div>', user)


def market_page(user, cells, dims, dim, q) -> str:
    tabs = "".join(f'<a class="btn{"" if d == dim else " sec"}" href="/market?dim={E(d)}">{E(l)}</a> ' for d, l in dims)
    tr = "".join(
        f'<tr><td class="l">{E(c["role"] or c["area"])}</td><td class="l">{E(c["level"] or "")}</td><td class="l">{E(c["industry"] or c["region"] or "")}</td>'
        f'<td class="l">{"оклад" if c["metric"] == "salary" else "вилка"}</td><td>{c["n_orgs"]}</td><td>{c["n_people"]}</td><td>{fmt(c["p25"])}</td>'
        f'<td><b>{fmt(c["median"])}</b></td><td>{fmt(c["p75"])}</td><td>{fmt(c["range_min"]) if c["range_min"] else ""}</td><td>{fmt(c["range_max"]) if c["range_max"] else ""}</td></tr>'
        for c in cells[:500])
    body = (f'<div class="tw"><table><thead><tr><th class="l">Роль / область</th><th class="l">Уровень</th><th class="l">Отрасль / регион</th><th class="l">Тип</th><th>Орг.</th><th>Чел.</th>'
            f'<th>P25</th><th>Медиана</th><th>P75</th><th>Мин вилки</th><th>Макс вилки</th></tr></thead><tbody>{tr}</tbody></table></div>'
            if tr else '<p class="note">Пока нет показателей, опубликованных по этому разрезу: нужны данные не менее чем от 5 организаций.</p>')
    return layout("Рынок", f'<div class="card"><h1>Рынок по данным участников</h1><p>{tabs}</p>'
                  f'<form method="get" action="/market"><input type="hidden" name="dim" value="{E(dim)}"><input name="q" value="{E(q)}" placeholder="поиск по роли"> <button class="sec" type="submit">Найти</button></form>'
                  f'<p class="note">Суммы gross, ₸/мес. Центр рынка — медиана значений организаций (каждая организация учитывается один раз). '
                  f'<a href="/market.csv?dim={E(dim)}">Скачать CSV</a></p>{body}</div>', user)


# ------------------------------------------------------------------ admin
def admin_invites(user, invites, new_code=None) -> str:
    box = ""
    if new_code:
        box = (f'<div class="box ok"><b>Приглашение создано.</b> Передайте ссылку (код показывается один раз):<br>'
               f'<code>/register?code={E(new_code)}</code><br><span class="note">Добавьте адрес сервиса перед путём.</span></div>')
    rows = "".join(
        f'<tr><td>{i["id"]}</td><td class="l">{E(i["org_label"])}</td><td class="l">{E(i["email_hint"])}</td><td>{E(i["expires_at"][:10])}</td>'
        f'<td class="l">{"использовано" if i["used_at"] else "отозвано" if i["revoked_at"] else "ожидает"}</td><td>'
        + ('' if i["used_at"] or i["revoked_at"] else
           f'<form class="inline" method="post" action="/admin/invites">{_csrf(user)}<input type="hidden" name="action" value="revoke"><input type="hidden" name="id" value="{i["id"]}"><button class="bad" type="submit">Отозвать</button></form>')
        + '</td></tr>' for i in invites)
    return layout("Приглашения", f"""{box}<div class="card"><h1>Приглашения</h1><form method="post" action="/admin/invites">{_csrf(user)}<input type="hidden" name="action" value="create">
<label>Организация (для себя)</label><input name="org_label"><label>Почта получателя (необязательно)</label><input name="email_hint" type="email">
<p><button type="submit">Создать приглашение</button></p></form></div>
<div class="card"><div class="tw"><table><thead><tr><th>#</th><th class="l">Организация</th><th class="l">Почта</th><th>Действует до</th><th class="l">Статус</th><th></th></tr></thead><tbody>{rows}</tbody></table></div></div>""", user)


def admin_orgs(user, orgs, msg=None) -> str:
    def btn(o, action, label, cls):
        return (f'<form class="inline" method="post" action="/admin/orgs">{_csrf(user)}<input type="hidden" name="org_code" value="{E(o["code"])}">'
                f'<input type="hidden" name="action" value="{action}"><button class="{cls}" type="submit">{label}</button></form>')
    rows = "".join(
        f'<tr><td class="l"><code>{E(o["code"])}</code></td><td class="l">{E(o["legal_name"])}<div class="note">БИН {E(o["bin"])} · {E(o["contact"])}</div></td>'
        f'<td class="l">{E(o["industry"])}<div class="note">{E(o["region"])} · {E(o["size_band"])}</div></td><td class="l">{E(o["email"])}</td>'
        f'<td class="l">{E(o["status"])}</td><td>{o["subs"]}</td><td>'
        + (btn(o, "approve", "Одобрить", "") if o["status"] != "approved" else btn(o, "suspend", "Приостановить", "bad")) + '</td></tr>' for o in orgs)
    return layout("Организации", f'<div class="card"><h1>Организации</h1><p class="note">Название и БИН видны только здесь; в данных и отчётах используется код.</p>'
                  f'<div class="tw"><table><thead><tr><th class="l">Код</th><th class="l">Организация</th><th class="l">Профиль</th><th class="l">Почта</th><th class="l">Статус</th><th>Загрузок</th><th></th></tr></thead>'
                  f'<tbody>{rows}</tbody></table></div></div>', user, msg)


def admin_submissions(user, subs, msg=None) -> str:
    rows = "".join(
        f'<tr><td>{s["id"]}</td><td class="l"><code>{E(s["org_code"])}</code></td><td class="l">{E(s["filename"])}</td><td>{E(s["effective_date"])}</td><td>{s["n_rows"]}</td>'
        f'<td>{E(s["uploaded_at"][:10])}</td><td class="l">{E(s["status"])}</td><td>'
        + (f'<form class="inline" method="post" action="/admin/submissions">{_csrf(user)}<input type="hidden" name="id" value="{s["id"]}"><button class="bad" type="submit">Отозвать</button></form>' if s["status"] == "active" else "")
        + '</td></tr>' for s in subs)
    return layout("Загрузки", f'<div class="card"><h1>Загрузки</h1><div class="tw"><table><thead><tr><th>#</th><th class="l">Организация</th><th class="l">Файл</th><th>Актуальность</th>'
                  f'<th>Строк</th><th>Загружен</th><th class="l">Статус</th><th></th></tr></thead><tbody>{rows}</tbody></table></div></div>', user, msg)


def admin_health(user, h) -> str:
    orgs = ", ".join(f"{E(k)}: {v}" for k, v in h["orgs"].items()) or "нет"
    rows = "".join(f'<tr><td class="l">{E(c["role"])}</td><td>{c["n_orgs"]}</td><td class="l">{E(c["reason"])}</td></tr>' for c in h["closest"])
    return layout("Пул", f"""<div class="card"><h1>Состояние пула</h1><div class="grid">
<div class="kpi"><div class="l">Организации</div><div class="v sm">{orgs}</div></div>
<div class="kpi"><div class="l">Активных загрузок</div><div class="v">{h['submissions']}</div></div>
<div class="kpi"><div class="l">Строк</div><div class="v">{h['rows']}</div></div>
<div class="kpi"><div class="l">Ролей опубликовано</div><div class="v">{h['roles_published']} / {h['roles_total']}</div></div></div></div>
<div class="card"><h2>Ближе всего к публикации</h2><div class="tw"><table><thead><tr><th class="l">Роль</th><th>Организаций</th><th class="l">Причина</th></tr></thead><tbody>{rows}</tbody></table></div>
<p class="note">Эти числа видны только администратору.</p></div>""", user)
