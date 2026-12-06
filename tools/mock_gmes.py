"""Simulador de GMES (sistema MES web) para testar os robôs sem o sistema real.

    python tools/mock_gmes.py            →  http://localhost:8765   (usuário demo / senha demo123)

Telas:
  /login       usuário + senha (cookie de sessão; expira em 30 min)
  /home        menu
  /producao    filtros (data início/fim, linha, turno, só abertas) → tabela + "Exportar Excel" (.xlsx)
  /qualidade   filtros (data, defeito) → tabela + "Exportar CSV" (; e vírgula decimal, como muitos MES)
Usuários: demo/demo123 · expira/expira123 (simula senha expirada)

Aviso pós-login: depois de cada login, as telas mostram (com atraso, como um sistema real) uma janela
"Comunicado GMES" com fundo escuro que bloqueia os cliques — até alguém fechar no X.
  ?aviso_tardio=1 em qualquer tela  →  o aviso aparece 4 s depois (no meio do trabalho do robô)
  python tools/mock_gmes.py --sem-aviso   →  desliga o aviso pós-login
"""
from __future__ import annotations

import html
import io
import random
import secrets
import sys
import time
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

from openpyxl import Workbook

USERS = {"demo": "demo123", "expira": "expira123"}
SESSIONS: dict[str, tuple[str, float]] = {}
NOTICE_PENDING: set[str] = set()     # sessões que ainda vão ver o comunicado pós-login
NOTICE_ON = "--sem-aviso" not in sys.argv
NOTICE_HTML = """
<div id='aviso-fundo' style='display:none;position:fixed;inset:0;background:#0008;z-index:1000'></div>
<div id='aviso' class='modal' role='dialog' aria-labelledby='aviso-titulo' style='display:none;position:fixed;
 top:14%;left:50%;transform:translateX(-50%);width:540px;z-index:1001;background:#fff;border-radius:8px;
 box-shadow:0 10px 40px #0006'>
  <div style='display:flex;align-items:center;padding:12px 16px;border-bottom:1px solid #ddd'>
    <b id='aviso-titulo'>Comunicado GMES</b>
    <button type='button' class='close' aria-label='Fechar' onclick='fecharAviso()'
      style='margin-left:auto;background:none;color:#333;font-size:20px;padding:0 6px'>&times;</button>
  </div>
  <div style='padding:16px'>Atualização 4.2 instalada: nova tela de Expedição e melhorias na exportação.
   <br>Manutenção programada no domingo, das 02:00 às 04:00.</div>
</div>
<script>
 setTimeout(() => { document.getElementById('aviso-fundo').style.display = 'block';
                    document.getElementById('aviso').style.display = 'block'; }, __DELAY__);
 function fecharAviso() { document.getElementById('aviso').remove(); document.getElementById('aviso-fundo').remove();
                          fetch('/aviso/ok'); }
</script>"""
SESSION_TTL = 30 * 60
LINES = ["L1", "L2", "L3", "L4"]

CSS = """
body{font-family:Segoe UI,Arial;margin:0;background:#f3f5f9;color:#1d2330}
header{background:#0b3d91;color:#fff;padding:12px 20px;display:flex;gap:24px;align-items:center}
header a{color:#cfe0ff;text-decoration:none} main{padding:20px}
.card{background:#fff;border-radius:8px;padding:16px;box-shadow:0 1px 3px #0002;margin-bottom:16px}
label{display:inline-block;margin-right:14px} input,select{padding:6px;margin-left:4px}
button{padding:7px 14px;background:#0b3d91;color:#fff;border:0;border-radius:5px;cursor:pointer}
table{border-collapse:collapse;width:100%;font-size:13px} th,td{border:1px solid #ddd;padding:5px 8px}
th{background:#e8eefb} .error{color:#b00020;margin:8px 0} .muted{color:#667}
"""


def page(title: str, body: str, user: str | None = None) -> bytes:
    nav = ""
    if user:
        nav = (f"<a href='/home'>Início</a><a href='/producao'>Produção</a>"
               f"<a href='/qualidade'>Qualidade</a><a href='/expedicao'>Expedição</a><span style='margin-left:auto'>👤 {html.escape(user)}"
               f" · <a href='/logout'>Sair</a></span>")
    return (f"<!doctype html><html lang='pt-br'><head><meta charset='utf-8'><title>GMES · {title}</title>"
            f"<style>{CSS}</style></head><body><header><b>GMES</b>{nav}</header><main>{body}</main>"
            "</body></html>").encode("utf-8")


def production_rows(ini: date, fim: date, linha: str, turno: str, abertas: bool) -> list[list]:
    rows = []
    d = ini
    while d <= fim:
        for ln in ([linha] if linha and linha != "Todas" else LINES):
            for t in (["1", "2", "3"] if turno in ("", "Todos") else [turno]):
                rnd = random.Random(f"{d}{ln}{t}")
                for k in range(rnd.randint(2, 5)):
                    status = rnd.choice(["Aberta", "Aberta", "Fechada"])
                    if abertas and status != "Aberta":
                        continue
                    plan = rnd.randint(200, 2400)
                    real = int(plan * rnd.uniform(0.7, 1.05))
                    rows.append([
                        f"OP{d:%y%m%d}{ln[-1]}{t}{k:02d}", d, ln, t,
                        f"{rnd.randint(1, 999999):010d}", rnd.choice(["Gabinete", "Tampa", "Base", "Painel"]),
                        plan, real, round(real / plan * 100, 1), status,
                    ])
        d += timedelta(days=1)
    return rows


PROD_HEADER = ["Ordem", "Data", "Linha", "Turno", "Material", "Descrição", "Qtd Planejada",
               "Qtd Realizada", "Eficiência %", "Status"]


def quality_rows(ini: date, fim: date, defeito: str) -> list[list]:
    rows = []
    d = ini
    while d <= fim:
        rnd = random.Random(f"q{d}")
        for k in range(rnd.randint(3, 8)):
            df = rnd.choice(["Risco", "Amassado", "Mancha", "Folga"])
            if defeito and defeito != "Todos" and df != defeito:
                continue
            rows.append([f"NC{d:%y%m%d}{k:02d}", d.strftime("%d/%m/%Y"), rnd.choice(LINES), df,
                         rnd.randint(1, 40), f"{rnd.uniform(0.1, 9.9):.2f}".replace(".", ",")])
        d += timedelta(days=1)
    return rows


QUAL_HEADER = ["Nº NC", "Data", "Linha", "Defeito", "Quantidade", "Taxa %"]


def grouped_xlsx(rows: list[list], ini: date, fim: date) -> bytes:
    """Excel 'de relatório', cheio de células mescladas, como muitos MES exportam:
    título mesclado, cabeçalho em 2 níveis, uma faixa por linha de produção, a mesma data mesclada
    na vertical e subtotais."""
    wb = Workbook()
    ws = wb.active
    ws["A1"] = f"GMES — Produção agrupada por linha ({ini:%d/%m/%Y} a {fim:%d/%m/%Y})"
    ws.merge_cells("A1:H1")
    for col, name in zip("ABGH", ["Ordem", "Data", "Eficiência %", "Status"]):
        ws[f"{col}3"] = name
        ws.merge_cells(f"{col}3:{col}4")
    ws["C3"] = "Material"
    ws.merge_cells("C3:D3")
    ws["C4"], ws["D4"] = "Código", "Descrição"
    ws["E3"] = "Quantidade"
    ws.merge_cells("E3:F3")
    ws["E4"], ws["F4"] = "Planejada", "Realizada"
    r = 5
    for linha in LINES:
        grupo = [x for x in rows if x[2] == linha]
        if not grupo:
            continue
        ws[f"A{r}"] = f"Linha {linha}"
        ws.merge_cells(f"A{r}:H{r}")
        r += 1
        start_day, last_day = r, None
        for op, d, _ln, _t, mat, desc, plan, real, efic, status in grupo:
            if d != last_day and last_day is not None and r - 1 > start_day:
                ws.merge_cells(f"B{start_day}:B{r - 1}")       # mesma data mesclada na vertical
            if d != last_day:
                start_day, last_day = r, d
                ws[f"B{r}"] = d
            for col, v in zip("ACDEFGH", [op, mat, desc, plan, real, efic, status]):
                ws[f"{col}{r}"] = v
            r += 1
        if r - 1 > start_day:
            ws.merge_cells(f"B{start_day}:B{r - 1}")
        ws[f"A{r}"] = f"Subtotal {linha}"
        ws.merge_cells(f"A{r}:D{r}")
        ws[f"E{r}"], ws[f"F{r}"] = sum(x[6] for x in grupo), sum(x[7] for x in grupo)
        r += 1
    ws[f"A{r}"] = "Total geral"
    ws.merge_cells(f"A{r}:D{r}")
    ws[f"E{r}"], ws[f"F{r}"] = sum(x[6] for x in rows), sum(x[7] for x in rows)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


EXP_HEADER = ["Remessa", "Doca", "Turno", "Volumes", "Peso kg", "Urgente"]


def expedicao_rows(dia: str, turno: str, urgente: bool) -> list[list]:
    rnd = random.Random(f"exp{dia}")
    rows = []
    for k in range(12):
        t = str(rnd.randint(1, 3))
        u = rnd.random() < 0.4
        if turno not in ("", "Todos") and t != turno[-1]:
            continue
        if urgente and not u:
            continue
        rows.append([f"RM{k:04d}", f"D{rnd.randint(1, 6)}", t, rnd.randint(1, 80),
                     round(rnd.uniform(10, 900), 2), "Sim" if u else "Não"])
    return rows


def spreadsheetml(rows: list[list]) -> bytes:
    """'Excel 2003 XML' (.xls que na verdade é XML) — com título e linha de TOTAL, como sistemas legados."""
    def cell(v):
        kind = "Number" if isinstance(v, (int, float)) else "String"
        return f'<Cell><Data ss:Type="{kind}">{html.escape(str(v))}</Data></Cell>'
    body = ['<Row><Cell><Data ss:Type="String">Relatório de Expedição</Data></Cell></Row>', "<Row></Row>",
            "<Row>" + "".join(cell(h) for h in EXP_HEADER) + "</Row>"]
    body += ["<Row>" + "".join(cell(v) for v in r) + "</Row>" for r in rows]
    body.append(f'<Row><Cell><Data ss:Type="String">Total</Data></Cell><Cell ss:Index="4">'
                f'<Data ss:Type="Number">{sum(r[3] for r in rows)}</Data></Cell></Row>')
    xml = ('<?xml version="1.0"?><?mso-application progid="Excel.Sheet"?>'
           '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
           'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="Expedicao"><Table>'
           + "".join(body) + "</Table></Worksheet></Workbook>")
    return xml.encode("utf-8")


# Tela "difícil": busca por AJAX com 'carregando…' cobrindo a tela, lista que não é <select>,
# opções que chegam atrasadas, caixa estilizada e exportação com confirmação + nova aba.
EXPEDICAO_HTML = """
<style>
 .loading{position:fixed;inset:0;background:#0006;display:none;align-items:center;justify-content:center;
          color:#fff;font-size:22px;z-index:99}
 .dd{display:inline-block;position:relative;border:1px solid #999;padding:5px 10px;cursor:pointer;min-width:90px}
 .dd ul{display:none;position:absolute;left:0;top:30px;background:#fff;border:1px solid #999;margin:0;padding:0;
        list-style:none;z-index:5}
 .dd.open ul{display:block} .dd li{padding:5px 12px} .dd li:hover{background:#e8eefb}
 .fancy input{display:none} .fancy span{display:inline-block;width:16px;height:16px;border:2px solid #0b3d91;
        vertical-align:middle;margin-right:6px} .fancy input:checked+span{background:#0b3d91}
</style>
<div class='card'><h2>Expedição</h2>
  <label for='dia'>Dia</label><input type='date' id='dia'>
  <label for='doca'>Doca</label><select id='doca'><option>Carregando…</option></select>
  <span>Turno</span>
  <div class='dd' id='turno' role='combobox' aria-label='Turno'><span id='turno_txt'>Todos</span>
    <ul role='listbox'><li role='option'>Todos</li><li role='option'>Turno 1</li>
        <li role='option'>Turno 2</li><li role='option'>Turno 3</li></ul></div>
  <label class='fancy'><input type='checkbox' id='urgente'><span></span>Só urgentes</label>
  <button type='button' id='buscar'>Pesquisar</button>
</div>
<div class='card'><span id='qtd' class='muted'>Faça a pesquisa</span>
  <button type='button' id='exportar' style='margin-left:20px'>Exportar</button>
  <table id='grade'><thead><tr><th>Remessa</th><th>Doca</th><th>Turno</th><th>Volumes</th><th>Peso kg</th>
  <th>Urgente</th></tr></thead><tbody></tbody></table></div>
<div class='loading' id='loading'>Carregando…</div>
<script>
 const $ = s => document.querySelector(s);
 $('#dia').value = new Date().toISOString().slice(0, 10);
 setTimeout(() => { $('#doca').innerHTML = ['Todas','D1','D2','D3'].map(d => `<option>${d}</option>`).join(''); }, 1200);
 $('#turno').onclick = e => { const dd = $('#turno'); if (e.target.tagName === 'LI') {
     $('#turno_txt').textContent = e.target.textContent; dd.classList.remove('open'); } else dd.classList.toggle('open'); };
 const params = () => new URLSearchParams({dia: $('#dia').value,
     turno: $('#turno_txt').textContent.replace('Turno ', ''), urgente: $('#urgente').checked ? '1' : ''});
 $('#buscar').onclick = async () => {
   $('#loading').style.display = 'flex';
   const rows = await (await fetch('/expedicao/dados?' + params())).json();
   $('#grade tbody').innerHTML = rows.map(r => '<tr>' + r.map(c => `<td>${c}</td>`).join('') + '</tr>').join('');
   $('#qtd').textContent = rows.length + ' remessas';
   $('#loading').style.display = 'none';
 };
 $('#exportar').onclick = () => {
   if (!confirm('Deseja exportar os dados filtrados?')) return;
   window.open('/expedicao/export?' + params(), '_blank');
 };
</script>"""


class Handler(BaseHTTPRequestHandler):
    server_version = "GMES-Sim/1.0"

    def log_message(self, fmt, *args):  # silencioso
        pass

    # ------------------------------------------------------------ helpers
    def _user(self) -> str | None:
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "gmes_sid" and v in SESSIONS:
                user, ts = SESSIONS[v]
                if time.time() - ts < SESSION_TTL:
                    SESSIONS[v] = (user, time.time())
                    return user
        return None

    def _sid(self) -> str:
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "gmes_sid":
                return v
        return ""

    def _send(self, body: bytes, ctype="text/html; charset=utf-8", status=200, headers=None):
        sid = self._sid()
        late = "aviso_tardio=1" in self.path
        if ctype.startswith("text/html") and (sid in NOTICE_PENDING or late) and b"</body>" in body:
            # o comunicado aparece em toda tela até alguém fechar no X
            notice = NOTICE_HTML.replace("__DELAY__", "4000" if late else "700")
            body = body.replace(b"</body>", notice.encode("utf-8") + b"</body>")
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, to: str, headers=None):
        self.send_response(302)
        self.send_header("Location", to)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    @staticmethod
    def _date(q, key, default: date) -> date:
        try:
            return date.fromisoformat(q.get(key, [""])[0])
        except ValueError:
            return default

    # ------------------------------------------------------------ GET
    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        q = parse_qs(url.query)
        if url.path in ("/", "/login"):
            if self._user() is not None:   # já logado → vai para a home, como um sistema real
                return self._redirect("/home")
            return self._send(self._login_page())
        if url.path == "/aviso/ok":
            NOTICE_PENDING.discard(self._sid())
            return self._send(b"ok", "text/plain")
        if url.path == "/logout":
            return self._redirect("/login", {"Set-Cookie": "gmes_sid=; Max-Age=0"})
        user = self._user()
        if user is None:
            return self._redirect("/login?next=" + url.path)
        if url.path == "/home":
            return self._send(page("Início", "<div class='card'><h2>Bem-vindo ao GMES</h2>"
                                   "<p><a href='/producao'>Produção</a> · <a href='/qualidade'>Qualidade</a>"
                                   "</p></div>", user))
        today = date.today()
        if url.path == "/producao/export_agrupado":
            ini = self._date(q, "ini", today - timedelta(days=1))
            fim = self._date(q, "fim", today)
            rows = production_rows(ini, fim, q.get("linha", ["Todas"])[0], q.get("turno", ["Todos"])[0],
                                   q.get("abertas", [""])[0] == "1")
            time.sleep(0.8)
            return self._send(grouped_xlsx(rows, ini, fim),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                              headers={"Content-Disposition": 'attachment; filename="producao_agrupada.xlsx"'})
        if url.path in ("/producao", "/producao/export"):
            ini = self._date(q, "ini", today - timedelta(days=1))
            fim = self._date(q, "fim", today)
            linha = q.get("linha", ["Todas"])[0]
            turno = q.get("turno", ["Todos"])[0]
            abertas = q.get("abertas", [""])[0] == "1"
            rows = production_rows(ini, fim, linha, turno, abertas)
            if url.path.endswith("export"):
                time.sleep(0.8)   # simula o servidor gerando o arquivo
                return self._send(self._xlsx(rows, ini, fim),
                                  "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                                  headers={"Content-Disposition":
                                           f'attachment; filename="producao_{ini:%Y%m%d}_{fim:%Y%m%d}.xlsx"'})
            return self._send(self._producao(q, ini, fim, linha, turno, abertas, rows, user))
        if url.path == "/expedicao":
            return self._send(page("Expedição", EXPEDICAO_HTML, user))
        if url.path == "/expedicao/dados":   # chamada AJAX da tela (demora como um sistema real)
            time.sleep(1.5)
            turno = q.get("turno", ["Todos"])[0]
            rows = expedicao_rows(q.get("dia", [str(today)])[0], turno, q.get("urgente", [""])[0] == "1")
            import json as _json
            return self._send(_json.dumps(rows).encode(), "application/json")
        if url.path == "/expedicao/export":
            time.sleep(0.6)
            turno = q.get("turno", ["Todos"])[0]
            rows = expedicao_rows(q.get("dia", [str(today)])[0], turno, q.get("urgente", [""])[0] == "1")
            return self._send(spreadsheetml(rows), "application/vnd.ms-excel",
                              headers={"Content-Disposition": 'attachment; filename="expedicao.xls"'})
        if url.path in ("/qualidade", "/qualidade/export"):
            ini = self._date(q, "ini", today - timedelta(days=6))
            fim = self._date(q, "fim", today)
            defeito = q.get("defeito", ["Todos"])[0]
            rows = quality_rows(ini, fim, defeito)
            if url.path.endswith("export"):
                time.sleep(0.5)
                buf = io.StringIO()
                buf.write(";".join(QUAL_HEADER) + "\r\n")
                for r in rows:
                    buf.write(";".join(str(c) for c in r) + "\r\n")
                return self._send(buf.getvalue().encode("cp1252"), "text/csv; charset=windows-1252",
                                  headers={"Content-Disposition": 'attachment; filename="qualidade.csv"'})
            return self._send(self._qualidade(ini, fim, defeito, rows, user))
        self._send(page("404", "<p>Página não encontrada</p>", user), status=404)

    # ------------------------------------------------------------ POST (login)
    def do_POST(self):  # noqa: N802
        if urlparse(self.path).path != "/login":
            return self._send(b"", status=405)
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode("utf-8"))
        user = form.get("usuario", [""])[0].strip()
        pw = form.get("senha", [""])[0]
        nxt = form.get("next", ["/home"])[0] or "/home"
        time.sleep(0.3)
        if USERS.get(user) != pw:
            return self._send(self._login_page("Usuário ou senha inválidos."), status=200)
        if user == "expira":
            return self._send(page("Senha expirada", "<div class='card'><h2>Sua senha expirou</h2>"
                                   "<p class='error' role='alert'>Senha expirada. Defina uma nova senha.</p>"
                                   "<label>Nova senha <input type='password' id='nova'></label></div>"))
        sid = secrets.token_hex(16)
        SESSIONS[sid] = (user, time.time())
        if NOTICE_ON:
            NOTICE_PENDING.add(sid)
        self._redirect(nxt if nxt.startswith("/") else "/home",
                       {"Set-Cookie": f"gmes_sid={sid}; HttpOnly; Path=/"})

    # ------------------------------------------------------------ telas
    def _login_page(self, error: str = "") -> bytes:
        nxt = parse_qs(urlparse(self.path).query).get("next", ["/home"])[0]
        err = f"<div class='error' role='alert'>{html.escape(error)}</div>" if error else ""
        return page("Login", f"""
          <div class='card' style='max-width:360px;margin:60px auto'>
            <h2>Acesso ao GMES</h2>{err}
            <form method='post' action='/login'>
              <input type='hidden' name='next' value='{html.escape(nxt)}'>
              <p><label for='usuario'>Usuário</label><br><input id='usuario' name='usuario' autocomplete='username'></p>
              <p><label for='senha'>Senha</label><br><input id='senha' name='senha' type='password'></p>
              <button type='submit'>Entrar</button>
            </form>
            <p class='muted'>Simulador · demo / demo123</p>
          </div>""")

    def _producao(self, q, ini, fim, linha, turno, abertas, rows, user) -> bytes:
        opt = lambda vals, cur: "".join(  # noqa: E731
            f"<option{' selected' if v == cur else ''}>{v}</option>" for v in vals)
        params = urlencode({"ini": ini, "fim": fim, "linha": linha, "turno": turno,
                            "abertas": "1" if abertas else ""})
        body_rows = "".join("<tr>" + "".join(
            f"<td>{c:%d/%m/%Y}</td>" if isinstance(c, date) else f"<td>{html.escape(str(c))}</td>"
            for c in r) + "</tr>" for r in rows[:200])
        return page("Produção", f"""
          <div class='card'><h2>Acompanhamento de Produção</h2>
            <form method='get' action='/producao' id='filtros'>
              <label for='ini'>Data início</label><input type='date' id='ini' name='ini' value='{ini}'>
              <label for='fim'>Data fim</label><input type='date' id='fim' name='fim' value='{fim}'>
              <label for='linha'>Linha</label><select id='linha' name='linha'>{opt(['Todas'] + LINES, linha)}</select>
              <label for='turno'>Turno</label><select id='turno' name='turno'>{opt(['Todos', '1', '2', '3'], turno)}</select>
              <label><input type='checkbox' id='abertas' name='abertas' value='1'{' checked' if abertas else ''}> Somente abertas</label>
              <button type='submit'>Pesquisar</button>
            </form></div>
          <div class='card'>
            <div style='display:flex;justify-content:space-between;align-items:center'>
              <span class='muted'>{len(rows)} registros</span>
              <span><a href='/producao/export?{params}'><button type='button'>Exportar Excel</button></a>
              <a href='/producao/export_agrupado?{params}'><button type='button'>Exportar Excel (agrupado)</button></a></span>
            </div>
            <table id='resultado'><thead><tr>{''.join(f'<th>{h}</th>' for h in PROD_HEADER)}</tr></thead>
            <tbody>{body_rows}</tbody></table></div>""", user)

    def _qualidade(self, ini, fim, defeito, rows, user) -> bytes:
        opt = "".join(f"<option{' selected' if v == defeito else ''}>{v}</option>"
                      for v in ["Todos", "Risco", "Amassado", "Mancha", "Folga"])
        params = urlencode({"ini": ini, "fim": fim, "defeito": defeito})
        body_rows = "".join("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in r) + "</tr>"
                            for r in rows)
        return page("Qualidade", f"""
          <div class='card'><h2>Não conformidades</h2>
            <form method='get' action='/qualidade'>
              <label for='ini'>De</label><input type='date' id='ini' name='ini' value='{ini}'>
              <label for='fim'>Até</label><input type='date' id='fim' name='fim' value='{fim}'>
              <label for='defeito'>Defeito</label><select id='defeito' name='defeito'>{opt}</select>
              <button type='submit'>Filtrar</button>
            </form></div>
          <div class='card'><a href='/qualidade/export?{params}'><button type='button'>Exportar CSV</button></a>
            <table id='nc'><thead><tr>{''.join(f'<th>{h}</th>' for h in QUAL_HEADER)}</tr></thead>
            <tbody>{body_rows}</tbody></table></div>""", user)

    @staticmethod
    def _xlsx(rows, ini, fim) -> bytes:
        wb = Workbook()
        ws = wb.active
        ws.title = "Produção"
        ws.append([f"GMES — Relatório de Produção ({ini:%d/%m/%Y} a {fim:%d/%m/%Y})"])
        ws.append([f"Gerado em {datetime.now():%d/%m/%Y %H:%M}"])
        ws.append([])
        ws.append(PROD_HEADER)
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()


def serve(port: int = 8765) -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return srv


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    print(f"Simulador GMES em http://localhost:{port}  (demo / demo123)  — Ctrl+C para sair")
    serve(port).serve_forever()
