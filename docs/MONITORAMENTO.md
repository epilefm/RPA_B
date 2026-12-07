# Monitoramento do RPA Hub (para a intranet)

O RPA Hub publica o estado de tudo o que está rodando, para outro sistema (a intranet) acompanhar
sem abrir o app. Liga em **Configurações → Identificação e monitoramento**.

## Identificação: quem é quem

| O quê | Onde aparece | Exemplo |
|---|---|---|
| **Agente**: cada instalação do RPA Hub (PC ou servidor) | `agente_id` (fixo, gerado uma vez) + `nome` (editável) | `a1b2c3d4e5f6` · `SERVIDOR-RPA` |
| **Robô** | `robo_id` (fixo, único no mundo) + `codigo` (curto, único no agente) | `9f8e7d6c5b4a` · `SAP-001` |
| **Responsável** pelo robô | `responsavel` (editor do robô → Geral) | `fulano` |
| **Execução** | `execucao_uid` (único no mundo) | `3c1f…` |

- O código (`SAP-001`, `MES-002`…) é único **dentro de um agente**. Dois PCs podem ter um `SAP-001` cada.
  Na intranet, mostre `agente + código` (ex.: `SERVIDOR-RPA · SAP-001`) e use `robo_id` como chave.
- **Tabelas de dados criadas pelos robôs** ganham um comentário no MySQL dizendo quem grava nelas:
  `RPA Hub · SAP-001 Estoque MB52 · agente SERVIDOR-RPA (a1b2c3d4e5f6) · resp. fulano`.
  Para listar todas:
  ```sql
  SELECT TABLE_NAME, TABLE_COMMENT FROM information_schema.TABLES
  WHERE TABLE_SCHEMA = DATABASE() AND TABLE_COMMENT LIKE 'RPA Hub%';
  ```
- A tabela `rpa_robos` tem `destino_mysql` (`banco.tabela (servidor)`). Assim dá para ver quais robôs,
  de quais PCs, gravam no seu banco.

## Dois canais (podem ser usados juntos)

### 1. Tabelas no MySQL (recomendado para vários PCs)

O RPA Hub cria sozinho, no banco escolhido (pode ser o mesmo da intranet):

| Tabela | Uma linha por | Atualizada |
|---|---|---|
| `rpa_agentes` | PC/servidor com RPA Hub | a cada 30 s (10 s com robô rodando) |
| `rpa_robos` | robô | a cada 30 s e logo após cada execução |
| `rpa_execucoes` | execução (com as etapas) | ao terminar cada execução |

- **Nada se perde se o banco cair.** As execuções ficam numa fila local e sobem quando o banco voltar.
  Reenviar não duplica, porque a chave é o `execucao_uid`.
- **Trocou o banco do monitoramento?** O histórico local inteiro é reenviado para o banco novo.
- **Robô apagado** continua em `rpa_robos` com `excluido = 1`, e o histórico dele não some.
- Use um usuário MySQL só com permissão nessas tabelas (`CREATE`, `ALTER`, `SELECT`, `INSERT`,
  `UPDATE`) e nas tabelas de dados dos robôs.

### 2. Arquivo JSON

`status_<AGENTE>.json`, numa pasta escolhida (padrão `%APPDATA%\RPAHub\monitor`; pode ser uma pasta
de rede). É reescrito a cada 30 s (10 s com robô rodando). A troca é atômica: quem lê nunca pega o
arquivo pela metade.

## Saber se o agente está vivo

O agente manda `ultimo_sinal` a cada 30 s (`intervalo_sinal_s`). O valor é gravado com o `NOW()` **do
servidor MySQL**, então relógios diferentes entre PCs não atrapalham.

| Situação | Como identificar |
|---|---|
| Online | `status = 'online'` e `ultimo_sinal` há menos de ~90 s |
| Fechado de propósito (Sair) | `status = 'encerrado'` |
| **Caiu / PC desligou / sem rede** | `status = 'online'`, mas `ultimo_sinal` antigo |

```sql
SELECT nome, computador, versao, executando, na_fila, erros_hoje, ultimo_sinal,
       CASE WHEN status = 'encerrado' THEN 'encerrado'
            WHEN TIMESTAMPDIFF(SECOND, ultimo_sinal, NOW()) > 3 * intervalo_sinal_s THEN 'sem_sinal'
            ELSE 'online' END AS situacao
FROM rpa_agentes ORDER BY nome;
```

## Estado de cada robô (`rpa_robos.estado`)

| estado | Significado |
|---|---|
| `executando` | rodando agora. `passo_atual` mostra a etapa, ex.: `4/9 · Passo 2: Carregar variante PCP` |
| `na_fila` | esperando vaga (limite de robôs, sessão SAP ou fila exclusiva) |
| `ok` | a última execução deu certo |
| `sem_dados` | a última execução rodou, mas não veio nada. **Nada foi apagado do banco** |
| `falhando` | a última execução falhou. `falhas_seguidas` diz quantas seguidas |
| `atrasado` | passou mais de 15 min do horário (`proxima_execucao`) e não rodou |
| `pausado` | desativado no RPA Hub |
| `nunca_executou` | criado, mas ainda não rodou |
| `excluido` | apagado no RPA Hub |

> Se o **agente** estiver sem sinal, considere todos os robôs dele "sem sinal", seja qual for o `estado`.

## Etapas de cada execução (`rpa_execucoes.passos`)

JSON com a lista das etapas, em ordem:

```json
[
  {"n": 1, "chave": "fila",     "etapa": "fila",     "nome": "Aguardar vaga para executar", "status": "ok", "inicio": "2026-12-06T07:00:02", "duracao_s": 0.0, "mensagem": ""},
  {"n": 2, "chave": "login",    "etapa": "login",    "nome": "Login e sessão SAP",          "status": "ok", "duracao_s": 4.1, "mensagem": ""},
  {"n": 3, "chave": "passo:1",  "etapa": "passo",    "nome": "Passo 1: Abrir transação MB52", "status": "ok", "duracao_s": 1.2, "mensagem": ""},
  {"n": 4, "chave": "passo:2",  "etapa": "passo",    "nome": "Passo 2: Preencher campo · ctxtWERKS-LOW", "status": "erro", "duracao_s": 15.3,
   "mensagem": "Passo 2 (set): elemento não encontrado na tela → wnd[0]/usr/ctxtWERKS-LOW (tela atual: transação MB52…)",
   "captura": "C:\\Users\\...\\RPAHub\\logs\\erro_Estoque_20261206_070023.png"},
  {"n": 5, "chave": "passo:3",  "etapa": "passo",    "nome": "Passo 3: Tecla F8 Executar", "status": "nao_executado"},
  {"n": 6, "chave": "extracao", "etapa": "extracao", "nome": "Extrair os dados",            "status": "nao_executado"},
  {"n": 7, "chave": "mysql",    "etapa": "destino",  "nome": "Gravar no MySQL (sap_estoque)", "status": "nao_executado"}
]
```

- `status` de cada etapa: `ok`, `erro`, `pulado`, `interrompido`, `nao_executado`, `executando`.
- Os valores digitados em campos **não** aparecem no nome da etapa (podem ser dados sensíveis).
- A etapa `navegador` (MES) mostra qual navegador abriu, ex.: `Abrir navegador (Google Chrome)`.
- `eventos`: o que aconteceu fora da sequência: nova tentativa, troca de navegador, divergência na
  conferência do banco.
- `destinos`: o resultado de cada destino:
  ```json
  [{"tipo": "excel", "status": "ok", "arquivo": "C:\\...\\estoque.xlsx", "linhas": 1240},
   {"tipo": "mysql", "status": "ok", "banco": "intranet", "tabela": "sap_estoque", "modo": "upsert",
    "linhas": 1240, "novas": 85, "alteradas": 12, "removidas": 0, "conferido": 1240}]
  ```
  `conferido` = linhas desta coleta contadas no banco **depois** de gravar. Se não bater com
  `linhas`, o `status` vira `divergente`.

### Tipo da falha (`categoria`)

Separa o problema do sistema, da automação, do navegador e do PC. Vem com uma `dica` do que fazer.

| categoria | Quer dizer |
|---|---|
| `senha` | login recusado, senha vencida, usuário bloqueado |
| `sistema_fora` | o sistema não abriu, ou abriu e não respondeu. No MES, **nenhum** navegador conseguiu: é o sistema ou a rede/VPN |
| `navegador` | os navegadores não abriram ou travaram (um outro navegador resolveria) |
| `sap_gui` | SAP Logon / scripting / conexão SAP |
| `automacao` | falhou num **passo** do robô (a tela mudou, campo não encontrado, filtro inválido) |
| `extracao` | os passos rodaram, mas a tabela não foi lida |
| `tratamento` | erro na escolha/conversão de colunas |
| `banco` | erro ao gravar no MySQL de destino |
| `arquivo` | erro ao gravar o Excel (arquivo aberto por alguém, pasta sem permissão) |
| `tempo` | passou do tempo máximo do robô |
| `configuracao` | falta conexão/perfil no robô |
| `interrompido` | parado pelo usuário |

## Consultas prontas

```sql
-- Painel: todos os robôs de todos os agentes
SELECT a.nome AS agente, r.codigo, r.nome, r.sistema, r.responsavel, r.estado, r.estado_texto,
       r.passo_atual, r.proxima_execucao, r.ultimo_sucesso, r.falhas_seguidas,
       r.ultima_etapa_falha, r.ultima_categoria, r.destino_mysql,
       TIMESTAMPDIFF(SECOND, a.ultimo_sinal, NOW()) > 3 * a.intervalo_sinal_s AS agente_sem_sinal
FROM rpa_robos r JOIN rpa_agentes a ON a.agente_id = r.agente_id
WHERE r.excluido = 0
ORDER BY FIELD(r.estado, 'falhando', 'atrasado', 'executando', 'na_fila', 'sem_dados', 'ok', 'pausado'), r.codigo;

-- Últimas falhas, com a etapa em que pararam
SELECT e.inicio, a.nome AS agente, e.codigo, e.robo_nome, e.etapa_falha, e.categoria, e.mensagem, e.dica
FROM rpa_execucoes e JOIN rpa_agentes a ON a.agente_id = e.agente_id
WHERE e.status = 'erro' ORDER BY e.inicio DESC LIMIT 50;

-- Falhas por tipo nos últimos 7 dias (sistema x automação x navegador x banco…)
SELECT categoria, COUNT(*) AS falhas FROM rpa_execucoes
WHERE status = 'erro' AND inicio >= NOW() - INTERVAL 7 DAY GROUP BY categoria ORDER BY falhas DESC;

-- MySQL 8: abrir as etapas de uma execução em linhas
SELECT p.* FROM rpa_execucoes e,
  JSON_TABLE(e.passos, '$[*]' COLUMNS (
    n INT PATH '$.n', nome VARCHAR(300) PATH '$.nome', status VARCHAR(20) PATH '$.status',
    duracao_s DECIMAL(10,1) PATH '$.duracao_s', mensagem VARCHAR(600) PATH '$.mensagem')) p
WHERE e.execucao_uid = ?;

-- Etapas que mais falham (onde a automação costuma quebrar)
SELECT e.codigo, e.etapa_falha, COUNT(*) AS vezes FROM rpa_execucoes e
WHERE e.status = 'erro' AND e.inicio >= NOW() - INTERVAL 30 DAY
GROUP BY e.codigo, e.etapa_falha ORDER BY vezes DESC LIMIT 20;
```

## Exemplo de rota na intranet (Express + mysql2)

```js
// routes/Tools/rpa.routes.js
const express = require("express");
const db = require("../../config/db");
const router = express.Router();

router.get("/rpa/painel", async (req, res) => {
  try {
    const [agentes] = await db.promise().query(`
      SELECT *, CASE WHEN status = 'encerrado' THEN 'encerrado'
                     WHEN TIMESTAMPDIFF(SECOND, ultimo_sinal, NOW()) > 3 * intervalo_sinal_s THEN 'sem_sinal'
                     ELSE 'online' END AS situacao
      FROM rpa_agentes`);
    const [robos] = await db.promise().query("SELECT * FROM rpa_robos WHERE excluido = 0");
    res.json({ agentes, robos });
  } catch (e) { res.status(500).json({ erro: e.message }); }
});

router.get("/rpa/execucoes/:uid", async (req, res) => {
  const [[exec]] = await db.promise().query(
    "SELECT * FROM rpa_execucoes WHERE execucao_uid = ?", [req.params.uid]);
  if (!exec) return res.status(404).end();
  for (const k of ["passos", "destinos", "eventos"]) exec[k] = JSON.parse(exec[k] || "[]");
  res.json(exec);
});

module.exports = router;
```

## Formato do JSON (`status_<AGENTE>.json`)

```jsonc
{
  "schema": 1,
  "gerado_em": "2026-12-06T07:00:30",
  "agente": { "id": "a1b2c3d4e5f6", "nome": "SERVIDOR-RPA", "computador": "SRV01", "usuario_windows": "rpa",
              "versao": "1.0.0", "status": "online", "iniciado_em": "…", "ultimo_sinal": "…",
              "intervalo_sinal_s": 30, "agendador_ligado": true, "inicia_com_windows": true,
              "robos_total": 12, "robos_ativos": 11, "executando": 2, "na_fila": 1,
              "sap_gui": {"ok": true, "texto": "Conectado · 1 conexão(ões), 3 sessão(ões)"} },
  "hoje": { "execucoes": 140, "erros": 3, "linhas": 52310, "minutos_economizados": 960 },
  "conexoes": [ { "tipo": "MES", "nome": "GMES", "status": "ok", "navegador_preferido": "msedge",
                  "navegador_em_uso": "chrome", "navegador_com_falha": "msedge", … } ],
  "robos": [ { "id": "…", "codigo": "SAP-001", "nome": "Estoque MB52", "estado": "falhando",
               "estado_texto": "Falhando (2 seguidas)", "passo_atual": "", "proxima_execucao": "…",
               "falhas_seguidas": 2, "ultimo_sucesso": "…", "destinos": {"excel": {…}, "mysql": {…}},
               "ultima_execucao": { "uid": "…", "status": "erro", "etapa_falha": "Passo 2: …",
                                    "categoria": "automacao", "dica": "…", "passos": [ … ],
                                    "destinos": [ … ], "eventos": [ … ] } } ],
  "execucoes_recentes": [ … as últimas 20, mesmo formato de ultima_execucao … ]
}
```

O status das execuções no JSON e em `rpa_execucoes` usa os mesmos valores: `sucesso`, `erro`,
`sem_dados`, `interrompido`, `cancelado`.
