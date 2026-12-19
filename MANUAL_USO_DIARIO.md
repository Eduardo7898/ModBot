# 📘 Manual de Uso Diário — ModBot

> **Guia completo e prático** para o uso diário do bot no Discord.  
> Este manual explica todos os comandos de barra (`/`) disponíveis no dia a dia, para que servem, quem pode usar, como preencher cada opção e o que faz cada menu, botão ou formulário dentro deles.

---

## 📋 Índice Rápido dos Comandos

1. **Comunicação e Avisos**
   - [`/enviar_mensagem`](#-enviar_mensagem) — Enviar avisos e comunicados personalizados com embed, menções e imagem.
2. **Sugestões**
   - [`/painel_sugestoes`](#-painel_sugestoes) — Configurar, pré-visualizar e publicar painéis de sugestões (Música ou Geral).
3. **Atendimento e Tickets**
   - [`/ticket_painel`](#-ticket_painel) — Publicar o painel de abertura de tickets e definir canais de feedback/ranking.
   - [`/ticket_ranking`](#-ticket_ranking) — Enviar ou atualizar o ranking da equipe de atendimento.
4. **Presença e Ponto**
   - [`/presenca`](#-presenca) — Consultar relatórios de presença (geral ou individual) por período ou data.
   - [`/presenca_ranking`](#-presenca_ranking) — Ver o ranking de frequência (Top 20 membros com mais pontos).
5. **Recrutamento de Staff**
   - [`/painel_staff`](#-painel_staff) — Publicar o painel com o botão de candidatura para a Staff.
   - [`/form_staff`](#-form_staff) — Abrir ou fechar as candidaturas para Staff.
   - [`/reset_form_staff`](#-reset_form_staff) — Limpar a lista de quem já enviou ficha e liberar novas candidaturas.
6. **Administração**
   - [`/gerenciamento`](#-gerenciamento) — Painel administrativo completo para gerenciar módulos, canais, segurança, tickets, staff, equipes e visual do bot.

---

## 📣 Comunicação e Avisos

### `/enviar_mensagem`

**Para que serve:**  
Permite enviar comunicados, avisos ou anúncios estilizados (em formato de *embed* com título, texto formatado, cor personalizada, imagem e menções) para qualquer canal de texto do servidor.

**Quem pode usar:**  
Membros com o **Cargo Master** (ou administradores autorizados pelo sistema de permissões).

**Parâmetros do comando (opcionais ao digitar `/`):**
- **`mencionar`** *(opcional)*: Você pode digitar `@` para buscar um membro específico, `@everyone` ou `@here` já no momento de rodar o comando.
- **`foto`** *(opcional)*: Permite anexar uma imagem diretamente do seu computador/celular para aparecer dentro da mensagem. *(Precisa ser um arquivo de imagem).*

**Como usar na prática (passo a passo):**
1. Digite `/enviar_mensagem` em qualquer canal de texto (o painel de montagem aparece apenas para você, de forma privada).
2. Se quiser, preencha `mencionar` e/ou anexe uma `foto` antes de enviar o comando.
3. O bot abrirá o painel **✉️ Enviar Mensagem Personalizada** mostrando o resumo atual:
   - **📺 Canal de Destino** (por padrão, o canal onde você digitou o comando).
   - **📢 @everyone** (`❌ Não` ou `✅ Sim`).
   - **👥 Menções** selecionadas.
   - **🖼️ Foto Anexada** (nome do arquivo ou `Sem foto`).

**Menus e botões dentro do painel:**
- **Menu `Selecione o canal de destino...`**: Lista os canais de texto do servidor para você escolher onde o aviso será publicado.
- **Menu `Marcar usuários ou cargos (opcional)...`**: Permite selecionar até **10 usuários ou cargos** para serem mencionados junto com a mensagem.
- **Botão `✍️ Escrever e Enviar`** *(verde)*: Abre um formulário (*modal*) com 3 campos:
  1. **Título (opcional):** Título em destaque no topo do embed (ex.: `Aviso Importante`).
  2. **Texto Livre (obrigatório):** Corpo da mensagem. Aceita formatação do Discord (`**negrito**`, `*itálico*`, listas) e até `@nome` digitado no texto (o bot tenta converter automaticamente em menção real).
  3. **Cor HEX (opcional):** Código da cor da barra lateral do embed (ex.: `#5865F2`). Se deixar vazio, usa a cor padrão azul/roxa.
- **Botão `📢 Alternar @everyone`** *(cinza)*: Liga ou desliga a marcação `@everyone` na mensagem final.

> 💡 **Dica:** Após enviar o formulário, o bot responde de forma privada confirmando o envio e mostrando um link direto **`Ver`** para você ir até a mensagem publicada.

---

## 💡 Sugestões

### `/painel_sugestoes`

**Para que serve:**  
Abre um estúdio interativo onde você configura, vê a prévia em tempo real e publica um **Painel de Sugestões** no servidor. Os membros clicam no botão do painel publicado para enviar sugestões sem poluir o chat.

**Quem pode usar:**  
Apenas **Administradores** do servidor.

**Como usar na prática (passo a passo):**
1. Digite `/painel_sugestoes`. O bot mostrará uma prévia privada com o resumo das configurações atuais e a aparência exata de como o painel ficará.
2. Use os menus e botões abaixo da prévia para ajustar tudo antes de publicar:

**Menus dentro do painel:**
1. **Menu `Escolha o tipo do painel...`:**
   - **🎵 Música:** Quando um membro clicar no botão do painel publicado, abrirá um formulário pedindo **Nome da música** e **Link (YouTube, Deezer ou Spotify)**. O bot valida o link, busca título/artista/capa automaticamente e envia no canal de destino com dois botões de votação para a comunidade: **`✅ Aprovar (0)`** e **`❌ Recusar (0)`** (cada membro vota uma única vez).
   - **💡 Geral:** Quando um membro clicar no botão, abrirá um formulário pedindo **Título** e **Descrição** da sugestão, enviando a ideia formatada no canal de destino.
2. **Menu `Escolha a cor do embed...`:**
   - Permite escolher uma cor predefinida ou selecionar **`🎨 Cor Hex Personalizada...`**, que abre um formulário para você digitar qualquer código hexadecimal de 6 dígitos (ex.: `#FF5500`).
3. **Menu `Canal de destino das respostas...`:**
   - **Obrigatório.** Define em qual canal de texto as sugestões enviadas pelos membros serão postadas.
4. **Menu `Canal para publicar o painel (opcional — padrão: canal atual)...`:**
   - Define onde o painel com o botão será enviado. Se não escolher nenhum, ele será publicado no mesmo canal em que você executou `/painel_sugestoes`.

**Botões dentro do painel:**
- **`✏️ Editar texto`:** Abre um formulário para personalizar o **Título do embed**, o **Texto / Descrição do embed** e o **Texto do botão** que os membros vão clicar.
- **`🖼️ Banner`:** Abre um formulário para colar a URL (`http://` ou `https://`) de uma imagem de banner para o painel (deixe vazio e envie para remover o banner).
- **`🚀 Publicar painel`:** Envia o painel definitivo no canal escolhido e exibe um link de confirmação **`Ver mensagem`**.

---

## 🎫 Atendimento e Tickets

### `/ticket_painel`

**Para que serve:**  
Publica no canal atual o **Painel Central de Atendimento**, onde os membros escolhem uma categoria para abrir um ticket privado com a equipe de suporte.

**Quem pode usar:**  
Usuários com acesso ao comando no servidor (requer que o módulo de **Tickets** esteja ativado).

**Como usar na prática:**
Ao executar `/ticket_painel`, o bot abre um formulário (**Configurar e Publicar Painel**) com 3 campos opcionais (já preenchidos caso tenham sido usados antes):
1. **ID do canal de feedback:** ID do canal onde serão registradas as notas de avaliação (1 a 5 estrelas) dadas pelos membros após o fechamento do ticket.
2. **ID do canal de ranking:** ID do canal onde o ranking da equipe de suporte será publicado e atualizado automaticamente.
3. **URL da imagem do painel:** Link (`http://` ou `https://`) de uma imagem/banner para aparecer no painel de tickets.

Ao enviar o formulário, o painel é publicado no canal atual com o menu **`Selecione uma opção`** contendo as categorias de ticket disponíveis.

**O que acontece no uso diário dentro de um Ticket aberto:**
- Quando um membro escolhe uma categoria no menu, o bot cria um canal privado `#ticket-N` visível apenas para o autor do ticket e para o cargo de suporte.
- **Assumir automaticamente:** Assim que um membro da equipe de suporte envia a primeira mensagem dentro do ticket, o bot registra automaticamente que aquele staff assumiu o atendimento e atualiza o ranking.
- **Botões dentro do canal do ticket:**
  - **`🔒 Fechar ticket`** *(vermelho)*: Pode ser clicado por quem abriu o ticket ou pela equipe de suporte. O bot gera um arquivo de histórico completo (`.txt` com até 300 mensagens), envia para o canal de logs de tickets, envia o histórico + botões de avaliação de **⭐ 1 a ⭐ 5 estrelas** na DM (privado) de quem abriu o ticket e apaga o canal após 5 segundos.
  - **`➕ Adicionar membro`** *(cinza)*: Abre um formulário pedindo o **ID ou Menção do Usuário** para dar permissão de leitura e envio de mensagens a outro membro dentro daquele ticket.

---

### `/ticket_ranking`

**Para que serve:**  
Envia ou atualiza imediatamente o **Ranking da Staff de Atendimento** (mostrando quem mais assumiu tickets e as médias de avaliação em estrelas).

**Quem pode usar:**  
Membros do servidor (requer módulo de **Tickets** ativo).

**Como usar na prática:**
- Basta digitar `/ticket_ranking`.
- Se houver um **canal de ranking** configurado, o bot atualiza/envia o ranking nesse canal e confirma para você de forma privada.
- Se não houver um canal de ranking configurado, o bot exibe o embed do ranking diretamente para você na resposta privada.

---

## ⏰ Presença e Ponto

> **Observação de uso diário:** O registro diário de ponto dos membros é feito digitando **`!ponto`** (ou **`!checkin`**) no canal de ponto definido no servidor. Os comandos de barra abaixo servem para consultar relatórios e o ranking dessas presenças.

### `/presenca`

**Para que serve:**  
Consulta o relatório de presença geral do servidor (quem bateu ponto e quem faltou em cada dia) ou o relatório individual de um membro específico.

**Quem pode usar:**  
- **Relatório geral** (sem preencher `usuario`) ou **relatório de outro membro**: Apenas **Administradores / Cargo Master**.
- **Próprio relatório** (preenchendo `usuario` com você mesmo): Qualquer membro do servidor.

**Parâmetros do comando:**
- **`usuario`** *(opcional)*: Selecione um membro para ver o relatório individual dele. Se deixar vazio, mostra o relatório geral do servidor.
- **`periodo`** *(opcional — padrão: `all`)*: Escolha uma das opções sugeridas no autocompletar ou digite uma data específica:
  - `all` — Todo o histórico
  - `today` — Hoje
  - `7days` — Últimos 7 dias
  - `30days` — Últimos 30 dias
  - `DD/MM/AAAA` — Uma data exata (ex.: `15/12/2026`). *(Não aceita datas futuras).*

**O que aparece no resultado:**
- **Relatório Individual** *(resposta privada)*: Mostra quantidade de **✅ Dias Presentes**, **❌ Dias Ausentes** e a **📈 Taxa de Presença (%)**.
- **Relatório Geral** *(resposta no chat)*: Lista cada dia com os membros **Presentes** (com o horário do ponto ou `Isento` para quem tem o cargo especial) e os **Ausentes**.
  - Se o relatório tiver muitos dias, aparecem os botões **`◀`** e **`▶`** abaixo da mensagem para navegar entre as páginas (apenas quem executou o comando pode trocar de página).

---

### `/presenca_ranking`

**Para que serve:**  
Exibe o **Top 20** membros com maior número de pontos registrados no servidor, com pódio (`🥇`, `🥈`, `🥉`) e contagem de pontos.

**Quem pode usar:**  
Qualquer membro do servidor (requer módulo de **Presença** ativo).

**Como usar na prática:**  
Digite `/presenca_ranking`. O resultado aparece de forma privada apenas para você.

---

## 📋 Recrutamento de Staff

### `/painel_staff`

**Para que serve:**  
Envia no canal atual o **Painel de Candidatura para Staff**, com o texto explicativo e o botão vermelho **`📋 Quero me candidatar!`**.

**Quem pode usar:**  
Membros com o **Cargo Master** (requer módulo de **Recrutamento de Staff** ativo).

**Como funciona na prática (fluxo diário):**
1. Você publica o painel com `/painel_staff` no canal desejado.
2. Quando um membro clica em **`📋 Quero me candidatar!`** (e o formulário estiver aberto):
   - O bot cria um canal privado `#form-nomedousuario` visível só para o candidato.
   - Faz as perguntas cadastradas uma por uma. O candidato responde no chat (tem até 10 minutos por pergunta, ou pode digitar `cancelar` para desistir).
   - Ao terminar, o canal privado é fechado em 10 segundos e a ficha completa é enviada no **Canal de Respostas** da equipe.
3. **Botões na ficha enviada para a equipe:**
   - **`✅ Aprovar`** *(verde)*: Dá automaticamente o cargo de Staff aprovado ao candidato, registra o anúncio no **Canal de Resultados** e envia uma DM de parabéns ao membro.
   - **`❌ Reprovar`** *(vermelho)*: Marca a ficha como reprovada e envia uma DM educada agradecendo a participação.

---

### `/form_staff`

**Para que serve:**  
Abre ou fecha rapidamente as candidaturas no painel de Staff, sem precisar apagar o painel do canal.

**Quem pode usar:**  
Apenas **Administradores**.

**Parâmetro obrigatório:**
- **`aberto`**:
  - Escolha **`True`** para **abrir** o recrutamento (`🟢 ABERTO`).
  - Escolha **`False`** para **fechar** o recrutamento (`🔴 FECHADO`). Quem clicar no botão receberá o aviso de que o recrutamento está encerrado.

---

### `/reset_form_staff`

**Para que serve:**  
Limpa o histórico de quem já enviou candidatura (liberando para que todos possam tentar novamente em um novo processo seletivo), limpa bloqueios de formulários em andamento e remove eventuais canais `#form-*` que tenham ficado abertos.

**Quem pode usar:**  
Apenas **Administradores**.

**Como usar na prática:**  
Digite `/reset_form_staff`. O bot executa a limpeza e mostra um resumo privado com quantos registros, bloqueios e canais `#form-*` foram limpos.

---

## ⚙️ Administração

### `/gerenciamento`

**Para que serve:**  
É o **painel central administrativo** do bot. Tudo o que você precisa ajustar, ligar/desligar ou personalizar no dia a dia fica concentrado aqui em um menu interativo privado.

**Quem pode usar:**  
Membros com o **Cargo Master**.

**Como usar na prática:**  
Digite `/gerenciamento`. O bot abre a tela inicial com métricas do bot/servidor e o menu **`Selecione uma categoria administrativa...`** junto com o botão **`✖️ Fechar Console`**.

Dentro de cada categoria, você sempre terá os botões **`⬅️ Voltar`** (para voltar ao menu principal) e **`✖️ Fechar Console`**:

#### 1. `🧩 Módulos (Ativar / Desativar)`
- **Menu `Selecione um módulo para ativar/desativar...`:** Alterna (liga/desliga) cada sistema do servidor individualmente:
  - `🛡️ Sistema de Segurança`
  - `⏰ Sistema de Presença`
  - `🎫 Sistema de Tickets`
  - `👋 Boas-vindas e Saídas`
  - `🔊 Logs de Voz`
  - `📋 Recrutamento de Staff`
  - `🏷️ Set de Equipes`
- **Botões:** **`✅ Ativar Todos`** e **`⛔ Desativar Todos`**.

#### 2. `⏰ Sistema de Presença (Ponto)`
- **Menu de canal:** Seleciona o canal onde os membros devem usar `!ponto`.
- **Menu de cargo:** Seleciona o **Cargo Especial / Isento de Ponto** (membros com esse cargo aparecem como `Isento` nos relatórios).
- **Botões:** **`⏰ Alternar Módulo Presença`** (liga/desliga o módulo) e **`🔄 Sincronizar Histórico`** (varre mensagens `!ponto` recentes do canal para recuperar registros perdidos caso o bot tenha ficado offline).

#### 3. `📺 Canais e Logs`
- **Menu 1 (`Escolha qual canal deseja configurar...`):** Escolha entre `👋 Boas-vindas`, `🚪 Saídas`, `🔊 Logs de Voz` ou `🎫 Logs de Tickets`.
- **Menu 2 (`Selecione o canal de texto...`):** Define o canal de destino para o item escolhido acima.
- **Botão `🎨 Editar Cor / Imagem Boas-vindas`:** Abre um formulário para personalizar a cor e a imagem das mensagens de boas-vindas.

#### 4. `🛡️ Segurança e Cargos`
- **Menu de canal:** Define o canal que receberá os alertas de Anti-Raid (entrada de bots).
- **Botões:** **`🛡️ Alternar Anti-Raid`**, **`🚫 Alternar Anti-Spam`** e **`⚖️ Alternar Punição Anti-Raid`**.

#### 5. `🎫 Sistema de Tickets`
- **Menu 1:** Escolha qual botão/tipo de ticket deseja configurar.
- **Menu 2:** Selecione a categoria do Discord onde os canais desse tipo de ticket serão abertos.
- **Menu 3:** Selecione o **Cargo de Suporte** que terá acesso aos tickets.
- **Botões:**
  - **`📨 Publicar Painel de Tickets`:** Abre o mesmo formulário de publicação do `/ticket_painel`.
  - **`🎨 Texto e Visual`:** Abre formulário para editar o texto central, título e cor do painel de tickets.
  - **`🔘 Gerenciar Botões`:** Abre um submenu para **`🆕 Adicionar`**, **`✏️ Renomear / Editar`**, **`🗑️ Remover`** ou **`⬅️ Voltar`** nas opções/botões do painel de tickets.

#### 6. `📋 Recrutamento / Staff`
- **Menu 1:** Categoria do Discord onde os canais temporários `#form-...` serão criados.
- **Menu 2:** **Canal de Respostas** (onde chegam as fichas com os botões Aprovar/Reprovar).
- **Menu 3:** **Canal de Resultados** (onde o bot anuncia os aprovados).
- **Botões:**
  - **`🎖️ Cargo do Aprovado`:** Abre seletor para escolher qual cargo o candidato ganha ao ser aprovado.
  - **`🎮 Alternar Validação Roblox`:** Liga ou desliga a verificação automática do nick na API do Roblox na primeira pergunta.
  - **`🎨 Texto e Cor`:** Abre formulário para editar o texto e a cor do painel de candidatura.
  - **`❓ Perguntas`:** Abre um submenu com **`✏️ Editar Perguntas`**, **`🔄 Resetar ao Padrão`** e **`⬅️ Voltar`** para gerenciar as perguntas da entrevista.

#### 7. `🏷️ Set Equipe`
- **Menu 1:** Canal de texto onde o painel público com o botão **`🏷️ Peça Setagem`** será enviado.
- **Menu 2:** Selecione o cargo de uma equipe para cadastrar, editar ou remover.
- **Botões:**
  - **`➕ Cadastrar Equipe`:** Abre formulário para registrar a equipe selecionada.
  - **`📦 Cadastro em Lote`:** Permite cadastrar vários cargos de equipe de uma vez.
  - **`✏️ Editar Equipe`:** Edita nome/descrição da equipe vinculada ao cargo selecionado.
  - **`🗑️ Remover Equipe`:** Remove a equipe selecionada da lista.
  - **`📨 Enviar Painel`:** Publica o painel **`🏷️ Peça Setagem`** no canal escolhido. *(Quando um membro clica no botão do painel publicado, preenche Nick + Cargo em um formulário e escolhe sua equipe no menu suspenso, recebendo o cargo automaticamente).*

#### 8. `🎨 Personalização`
- **Menu 1:** Tipo de atividade do bot (Transmitindo, Jogando, etc.).
- **Menu 2:** Status do bot (Online, Ausente, Não Perturbe, Invisível).
- **Botões:** **`🎨 Cor do Sistema`**, **`✏️ Editar Frases (Transmitindo)`** e **`🔄 Resetar ao Padrão`**.

#### 9. `📜 Logs do Sistema`
- Exibe relatórios detalhados do banco de dados, APIs e cogs ativas.
- **Botão `🔄 Executar Verificação Agora`:** Roda uma checagem de saúde imediata do sistema.
