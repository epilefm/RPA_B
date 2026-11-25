# RPA Hub — Central de robôs SAP (MES em breve)

Uma central desktop para criar e rodar vários robôs de coleta de dados no SAP. Cada robô
faz login sozinho, roda a consulta, extrai e trata os dados, e salva em **Excel**, em
**MySQL** (uma tabela por consulta) ou nos dois.

```
pip install -r requirements.txt
python main.py            (ou dê dois cliques em "Abrir RPA Hub.bat")
```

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
4. Em **Destino**, escolha Excel (pasta e nome) e/ou MySQL (tabela e modo).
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

### Proteções da automação web

| Situação | O que o robô faz |
|---|---|
| Tela "carregando…" / spinner | Espera sumir antes de clicar ou ler |
| Caixa "Deseja exportar?" (confirm/alert) | Confirma e registra no log (o padrão do navegador seria cancelar) |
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

## Senha

- **Trocou a senha no SAP?** Use *Conexões → Trocar senha → "Já troquei"*.
- **A senha vai expirar?** Use *Trocar senha → "Aplicar quando expirar"*. Quando o SAP
  pedir a troca no login, o robô coloca a nova senha e passa a usá-la.
- **Proteção contra bloqueio:** se o SAP recusar uma senha, o RPA Hub não tenta de novo com
  ela até você atualizá-la. Assim seu usuário não é bloqueado por tentativas repetidas.

## MySQL

- A tabela é **criada automaticamente**, com tipos corretos (número, data, texto) e colunas
  em `snake_case` sem acento. Colunas novas que aparecerem no SAP são adicionadas sozinhas.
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
main.py                     entrada, instância única, log de erros
rpa_hub/
  models.py store.py        robôs, perfis, configurações (data.json em %APPDATA%\RPAHub)
  vault.py                  senhas no Gerenciador de Credenciais do Windows
  history.py                histórico (SQLite)
  treatment.py variables.py tratamento de dados, variáveis {hoje} {inicio_mes}…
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
