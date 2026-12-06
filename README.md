# RPA Hub — Central de robôs SAP (MES em breve)

Uma central desktop para criar e rodar vários robôs de coleta de dados no SAP. Cada robô
faz login sozinho, roda a consulta, extrai e trata os dados, e salva em **Excel**, em
**MySQL** (uma tabela por consulta) ou nos dois.

```
pip install -r requirements.txt
python main.py            (ou dê dois cliques em "Abrir RPA Hub.bat")
```

## Modo agente (sempre rodando)

- **O X da janela não fecha o RPA Hub.** A janela some e ele continua na bandeja do Windows (perto do
  relógio) rodando os agendamentos. Clique no ícone para abrir.
- **Encerrar de verdade:** botão direito no ícone → **Sair**. Ele pede confirmação e avisa se há robô
  rodando. O Gerenciador de Tarefas também encerra.
- O menu da bandeja mostra quantos robôs estão rodando e tem **Pausar/Retomar agendador**.
- **Configurações → Agente:**
  - **Iniciar junto com o Windows:** abre **maximizado** ao entrar no Windows. Usa o Agendador de
    Tarefas do Windows (pasta *RPA Hub*). Se a empresa bloquear o Agendador, usa a inicialização do
    Windows.
  - **Vigia:** a cada 5 min confere se o RPA Hub está aberto e, se não estiver, abre na bandeja (ex.:
    depois de um travamento). Se você escolheu **Sair**, o vigia respeita e não reabre até o próximo
    login ou até alguém abrir o app. Encerrar pelo Gerenciador de Tarefas conta como travamento: o
    vigia reabre.
- Com robô rodando, o Windows não entra em suspensão.
- O SAP GUI precisa de um usuário **logado** no Windows, então o agente roda na sessão do usuário (não
  como serviço). No servidor 24 h, deixe o usuário logado. Com a tela bloqueada geralmente funciona,
  mas teste uma vez.

## Configuração única do SAP GUI (por computador)

1. **SAP GUI → Opções → Acessibilidade e Scripts → Scripts**: marque *Ativar scripts* e
   **desmarque** "Notificar quando um script se conectar ao SAP GUI" e "Notificar quando um
   script abrir uma conexão".
2. O servidor precisa permitir scripting: parâmetro `sapgui/user_scripting = TRUE`
   (a equipe de Basis ativa pela RZ11). Se o RPA Hub disser "Scripting desativado", é isso.
3. **SAP GUI → Opções → Segurança → Configurações de segurança**: deixe em *Personalizado* e
   permita acesso à pasta `%APPDATA%\RPAHub\tmp`, para a exportação não abrir pop-up de
   permissão.

## Fluxo de uso

1. **Conexões → Nova conexão SAP**: entrada do SAP Logon, mandante, usuário e senha.
   A senha fica no Gerenciador de Credenciais do Windows, nunca em arquivo.
2. **Robôs → Novo robô**. Há três caminhos:
   - **Transação + variante** (recomendado): salve no SAP uma variante com os filtros que
     você usa. O robô abre a transação, carrega a variante, aperta F8 e extrai.
   - **Importar gravação (.vbs)**: no SAP, *Alt+F12 → Gravação e reprodução de scripts*.
     Grave a consulta uma vez e importe o arquivo. Se você gravou a exportação para o Excel,
     esses passos ficam desativados, porque o robô extrai sozinho.
   - **Do zero**: monte os passos manualmente.
3. Use **Testar**: o robô roda com a janela do SAP visível e mostra os dados, sem gravar
   nada.
4. Em **Destino**, use **Escolher colunas** para salvar só as colunas que interessam, com o nome e
   o tipo que você quiser (veja abaixo). Depois escolha Excel (pasta e nome) e/ou MySQL (tabela e
   modo).
5. Em **Agendamento** (cada robô tem o seu), escolha um modo:
   - **Repetir a cada X minutos ou horas**, dentro de uma janela de horário (ex.: a cada 20 min,
     das 06:00 às 22:00).
   - **Horários fixos nos dias da semana escolhidos** (ex.: 1× por dia; Seg/Qua/Sex às 07:00;
     toda segunda).
   - **A cada N dias** a partir de uma data.
   - **Mensal** em dias do mês (`1, 15, U`, onde `U` é o último dia).

   O editor mostra as próximas 5 execuções. Se o PC estava desligado no horário, o robô pode
   rodar assim que o app abrir (no mesmo dia).

## Como os robôs não atrapalham um ao outro

- O login é feito **uma vez** por conexão. Se o SAP já estiver logado, ele é reaproveitado.
- Cada execução abre a **sua própria sessão** do SAP (como `/o`), minimizada, e fecha ao
  terminar. A janela em que você está trabalhando nunca é tocada.
- O SAP permite **6 sessões por login**. O campo "Robôs simultâneos" no perfil (padrão 4)
  limita quantos robôs rodam ao mesmo tempo. Os demais esperam na fila.
- **Limite geral** (Configurações → Robôs em paralelo): passou dele, o card mostra
  **"Na fila"** com a posição. Dá para cancelar.
- **Fila exclusiva** (opcional, aba Geral): robôs com o mesmo nome de fila rodam **um de cada
  vez**. Use para robôs que dependem um do outro, que usam uma transação pesada ou que gravam
  na mesma tabela. O card mostra **"Aguardando"** e quem está na frente.
- **Tempo máximo** por robô (padrão 20 min): se travar, o robô é interrompido. Se não
  responder, a janela SAP dele é fechada e a vaga é liberada à força, para um robô travado
  não segurar os outros.
- **Mesmo robô duas vezes:** nunca roda em paralelo consigo mesmo. Nos modos de intervalo, a
  vez que coincidir com uma execução ainda em andamento é pulada. Nos horários fixos, ela roda
  logo depois que a atual terminar.

## MES / GMES (web)

O MES usa o **Playwright**, que controla o navegador (Edge ou Chrome, já instalados no
Windows). Não precisa de API.

- **Invisível:** o navegador roda em segundo plano. O botão *Testar* mostra o navegador.
- **Vários robôs ao mesmo tempo:** cada um abre um navegador isolado. O limite fica em
  Conexões → MES → *Robôs simultâneos* (padrão 3).
- **Login uma vez:** a sessão (cookies) é salva e reaproveitada pelos outros robôs. Se
  expirar, um robô refaz o login e os demais aproveitam.
- **Download do Excel/CSV capturado direto**, sem janela de "Salvar como". O arquivo é lido
  sozinho: `.xlsx`, `.xls`, `.xls` que na verdade é HTML, ou CSV com `;` ou `,`. As linhas
  de título acima do cabeçalho são puladas.
- **Erro:** uma captura da tela é salva em `%APPDATA%\RPAHub\logs\erro_*.png`, mostrando onde
  travou.

### Criar um robô MES

1. **Conexões → Nova conexão MES**: endereço, usuário e senha. Use *Testar login*.
2. **Novo robô → MES → Gravar no navegador**: o navegador abre já logado. Navegue até a tela,
   aplique os filtros, clique em **Exportar Excel** e **feche o navegador**. Os cliques viram
   passos. Se você gravar o login, esses passos são removidos e a senha não é guardada.
3. Troque datas fixas por variáveis (`{hoje}`, `{hoje-7}`…), escolha o destino
   (Excel/MySQL), o agendamento, e **Testar**.

### Avisos e passos opcionais

- **Conexões → MES → Fechar sozinho avisos/comunicados** (ligado por padrão). Se a detecção
  automática não achar o X de algum aviso, informe o botão em *Botão que fecha o aviso*
  (ex.: `#modalAviso .close`).
- **Coluna "Opcional"** nos passos (MES e SAP): se o elemento não aparecer em 3 s, o robô **pula** o
  passo em vez de falhar. Use para pop-ups que aparecem só às vezes. No SAP, por exemplo, uma janela
  `wnd[1]` de informação que vem em alguns dias.

### Navegador reserva

Às vezes o site deixa de abrir num navegador e continua abrindo em outro. Em **Conexões → MES**:

- **Navegador** preferido: Edge, Chrome, **Chromium embutido** ou **Firefox embutido**. Os embutidos
  são do próprio robô, independentes do Edge/Chrome do PC (e o Firefox usa outro motor).
- **Tentar nos outros** (ligado por padrão): se o preferido não abrir, travar ou não carregar o
  sistema, o robô tenta sozinho no próximo (Edge → Chrome → Chromium → Firefox) e **lembra por 6 h**
  qual funcionou. Depois disso, volta a tentar o preferido. O card da conexão mostra
  "⚠ usando Chrome — o Edge falhou há pouco".
- **Nenhum navegador abriu o sistema?** Então o problema é o sistema, a rede ou a VPN, não o navegador.
  A execução é marcada como *Sistema fora do ar ou sem rede*.
- Erro **dentro** da tela (campo não encontrado) não troca de navegador: é ajuste da automação.
- **Instalar navegadores reserva** baixa o Chromium e o Firefox embutidos (~300 MB, uma vez por PC).

### Proteções da automação web

| Situação | O que o robô faz |
|---|---|
| Tela "carregando…" / spinner | Espera sumir antes de clicar ou ler |
| Caixa "Deseja exportar?" (confirm/alert) | Confirma e registra no log (o padrão do navegador seria cancelar) |
| **Aviso/comunicado que abre sozinho** (ex.: janela de atualizações depois do login) | Fecha pelo X, Fechar ou OK (ou Esc) e registra no log e na execução. Só fecha o que aparece ao entrar, ao abrir uma página ou na frente de um clique. Janela que o próprio robô abre num passo não é tocada |
| Você gravou o clique no X do aviso, mas desta vez ele não veio | O passo é pulado em vez de falhar |
| Exportar abre uma aba nova | Captura o download de qualquer aba e continua na aba nova, se ela tiver conteúdo |
| Lista que não é `<select>` (Kendo, Select2…) | Abre a lista e clica na opção pelo texto |
| Opções que carregam depois | Espera a opção aparecer. Se não existir, mostra as opções disponíveis |
| Caixa de seleção estilizada | Clica no rótulo, como uma pessoa faria |
| Campo com máscara que ignora o preenchimento | Digita tecla por tecla |
| Sessão cai no meio | Entra de novo e repete a partir da última tela aberta |
| Sistema fora do ar ou sem VPN | Mostra uma mensagem clara, sem o erro técnico |
| Falha passageira | Tenta de novo (configurável por robô em "Se falhar") |
| Coleta vazia | **Não** grava nada: o Excel fixo e a tabela do banco ficam como estavam |

### Excel com células mescladas

Relatórios "bonitos" de MES costumam ter células mescladas. O robô lê assim:

| No arquivo | Vira |
|---|---|
| Título mesclado no topo | Ignorado |
| Cabeçalho em 2 níveis ("Quantidade" sobre "Planejada / Realizada") | Colunas `Quantidade Planejada`, `Quantidade Realizada` |
| Mesma Data ou Linha mesclada na vertical para várias linhas | O valor é repetido em cada linha |
| Faixa de grupo ("Linha L1" ocupando a largura toda) | Coluna **Grupo** nas linhas daquele grupo |
| Linhas de Subtotal / Total geral | Removidas |
| "Excel" que é HTML com `colspan`/`rowspan`, ou Excel 2003 XML | Mesmo tratamento, sem deslocar colunas |

Vale também para o passo "Ler tabela da página". Arquivos `.xlsx` acima de 25 MB são lidos em
modo econômico, sem informação de mescla.

### Simulador (treinar sem o GMES)

```
python tools/mock_gmes.py        →  http://localhost:8765   (demo / demo123)
```

- **Produção:** filtros + exportar Excel, e "Exportar Excel (agrupado)", cheio de células mescladas.
- **Qualidade:** exportar CSV.
- **Expedição:** a tela "difícil", com carregando, lista falsa, opções atrasadas, caixa estilizada, confirmação e nova aba no exportar, e arquivo em Excel 2003 XML com linha de Total.

## Acessibilidade

- **Atalhos:** Ctrl+N (novo robô), Ctrl+F (buscar), Ctrl+1…4 (telas), F5 (atualizar).
- **Foco:** contorno visível ao navegar com Tab; os botões só com ícone têm nome para leitores de tela.
- **Tamanho da interface:** 100% a 175% (Configurações).
- **Avisos:** os de erro ficam 10 s na tela; clique fecha.

## Onde o robô parou (rastro por etapa)

Cada execução registra **cada etapa**: fila, login, cada passo, extração, tratamento, Excel e MySQL.
Para cada uma ficam o status, o horário, a duração e a mensagem. Em **Execuções**, a coluna
**Parou em** mostra a etapa da falha. Dê duplo clique para ver:

- todas as etapas, com ✔ ok · ✖ erro · ○ não executado;
- **o tipo da falha** (login/senha, sistema fora do ar, navegador, SAP GUI, passo da automação, banco,
  Excel, tempo máximo…) e **o que fazer**;
- o resultado de cada destino, com a **conferência no banco**: depois de gravar, o robô conta as
  linhas desta coleta no MySQL e avisa se não bater;
- novas tentativas e trocas de navegador;
- **a captura da tela** no momento do erro (MES e SAP);
- **Copiar detalhes**, que copia tudo em JSON para mandar a quem for analisar.

## Identificação e monitoramento (intranet)

- Cada RPA Hub é um **agente**, com ID e nome (Configurações). Cada robô tem um **código** (`SAP-001`,
  `MES-002`…) e um **responsável** (editor → Geral).
- As tabelas que os robôs criam no MySQL ganham um comentário com o código, o agente e o responsável.
- **Configurações → Monitoramento** publica o estado de tudo a cada 30 s (10 s com robô rodando):
  agentes online/sem sinal, robôs (executando, na fila, ok, falhando, atrasado, pausado), cada
  execução com as etapas e o que foi gravado em cada destino.
  - **JSON:** `status_<AGENTE>.json` numa pasta (pode ser de rede).
  - **MySQL:** tabelas `rpa_agentes`, `rpa_robos` e `rpa_execucoes` no banco da intranet. Vários PCs
    gravam no mesmo banco. Se o banco cair, nada se perde.
- Formato, consultas prontas e exemplo de rota para a intranet: **[docs/MONITORAMENTO.md](docs/MONITORAMENTO.md)**.

## Senha

- **Trocou a senha no SAP?** Use *Conexões → Trocar senha → "Já troquei"*.
- **A senha vai expirar?** Use *Trocar senha → "Aplicar quando expirar"*. Quando o SAP
  pedir a troca no login, o robô coloca a nova senha e passa a usá-la.
- **Proteção contra bloqueio:** se o SAP recusar uma senha, o RPA Hub não tenta de novo com
  ela até você atualizá-la. Assim seu usuário não é bloqueado por tentativas repetidas.

## Escolher colunas (estilo Power Query)

SAP e GMES costumam exportar dezenas de colunas, e muitas não interessam. Em **Destino → Escolher
colunas** (depois de um *Testar*) aparece a lista de colunas que o sistema devolveu, com a prévia da
tabela final ao lado:

| Na lista | Efeito |
|---|---|
| Marcar / desmarcar | Só as colunas marcadas vão para o banco (e para o Excel, se "Aplicar também no Excel" estiver marcado) |
| **Nome no destino** (duplo clique) | Vira o nome da coluna na tabela do banco e o cabeçalho no Excel. A coluna "No banco" mostra o nome final (`snake_case`) |
| **Tipo** | *Automático* (o robô detecta) ou forçado: texto, número inteiro, decimal, data, data e hora. Valor que não converte fica vazio, sem derrubar o robô |
| ↑ ↓ (Ctrl+↑ / Ctrl+↓) | A ordem da lista é a ordem das colunas |
| Buscar, Marcar todas, Desmarcar vazias | Para telas com muitas colunas. Os botões agem só nas colunas que aparecem na busca |

- **Coluna nova no sistema** (alguém mudou o layout ou a variante): por padrão ela é **ignorada** e a
  tabela continua igual. O log avisa quais foram ignoradas. Dá para trocar para *incluir
  automaticamente*.
- **Coluna escolhida que sumiu**: ela fica vazia e o log avisa.
- O robô acha a coluna mesmo que o cabeçalho mude só em maiúsculas, acentos ou espaços.
- Nomes que viram a mesma coluna no banco (`Qtd.` e `qtd`) e nomes reservados (`coletado_em`,
  `criado_em`, `atualizado_em`) são barrados ao aplicar.
- No modo *Atualizar por chave*, as colunas-chave precisam estar entre as escolhidas.
- **Usar todas** volta ao padrão: todas as colunas, com o nome original.
- Mudou as colunas de uma tabela que já existe? As colunas novas são adicionadas. As antigas continuam
  no banco, vazias nas linhas novas. Apague-as no banco se não precisar mais.

## Cada robô, sua tabela

- Ao ligar o MySQL, o nome da tabela é sugerido a partir do nome do robô (`sap_estoque_mb52`,
  `mes_producao`…). Se já existir, recebe `_2`, `_3`.
- Se você digitar uma tabela que outro robô já usa, o campo avisa na hora. Ao salvar, o RPA Hub explica
  o risco: no modo *Substituir*, um robô apagaria os dados do outro.
- **Duplicar** um robô cria a cópia já com outra tabela (`_2`) e outro Excel fixo (`_copia`).

## MySQL

- A tabela é **criada automaticamente**, com tipos corretos (número, data, texto) e colunas
  em `snake_case` sem acento. Sem escolha de colunas, as colunas novas que aparecerem no SAP são
  adicionadas sozinhas.
- Modos:
  - **Substituir**: apaga e regrava na mesma transação, então ninguém vê a tabela vazia.
  - **Acumular**: guarda histórico. Filtre pela coluna `coletado_em`.
  - **Atualizar por chave** (para telas atualizadas com frequência): insere as linhas novas e só
    atualiza os valores das existentes. Colunas de controle:
    - `criado_em`: quando a linha apareceu pela primeira vez;
    - `atualizado_em`: quando algum valor **mudou de fato**;
    - `coletado_em`: última coleta em que a linha veio.

    Para as linhas que sumiram do SAP, você escolhe entre **manter** (a data em `coletado_em`
    para de avançar) ou **apagar**. Se a chave escolhida não for única, o robô avisa com um
    exemplo. O botão *Escolher…* lista as colunas da última execução de teste.
- **Também guardar histórico**: além da tabela principal, acumula cada coleta em
  `<tabela>_historico`.
- **Retenção**: por padrão os dados são guardados para sempre. Opcionalmente, apaga o
  histórico com mais de 6 meses, 1 ano, 2 ou 3 anos.
- Coleta que volta vazia **nunca apaga nada** da tabela, para não perder dados se o SAP falhar.

## Tratamento automático

Números no formato SAP (`1.234,56`, `150-` negativo), datas (`23.11.2026`), espaços, colunas
vazias e cabeçalhos repetidos a cada página são tratados automaticamente. Códigos com zero à
esquerda (material `000000000012345`) continuam como texto.

## Estrutura

```
main.py                     entrada, instância única, --startup / --watchdog, log de erros
rpa_hub/
  agent.py                  modo agente: iniciar com o Windows, vigia, não dormir com robô rodando
  trace.py                  rastro por etapa + tipo da falha
  monitor.py                status para a intranet (JSON + tabelas rpa_* no MySQL)
  models.py store.py        robôs, perfis, configurações (data.json em %APPDATA%\RPAHub)
  vault.py                  senhas no Gerenciador de Credenciais do Windows
  history.py                histórico (SQLite)
  treatment.py variables.py tratamento de dados, escolha de colunas, variáveis {hoje} {inicio_mes}…
  sap/gui.py                login, troca de senha, pool de sessões, limite de 6 sessões
  sap/executor.py           executa os passos
  sap/extract.py            grade ALV (exporta ou lê direto), lista %pc, table control
  sap/vbs_import.py         converte gravação .vbs em passos
  outputs/excel.py mysql.py destinos
  engine/runner.py          execução paralela (QThreadPool)
  engine/scheduler.py       agendador
  ui/                       interface PySide6 (tema, componentes, páginas, editor)
```

Dados e logs: `%APPDATA%\RPAHub` (data.json, history.db, logs\AAAA-MM-DD.log).

## Gerar o .exe (opcional)

```
pip install pyinstaller
pyinstaller --noconsole --name "RPA Hub" --hidden-import win32timezone main.py
```
