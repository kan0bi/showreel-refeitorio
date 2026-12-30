# SHOWREEL REFEITORIO

Aplicação web progressiva (PWA) para reservas de almoço no refeitório:
a cozinha publica a ementa (2 pratos de Carne, 1 de Peixe, 1 Vegan e 1 de Dieta), os colaboradores escolhem o prato até às **16h00 do dia útil anterior** (almoço de segunda → sexta às 16h00),
confirmam a presença no próprio dia e a cozinha acompanha os confirmados em tempo real, com PDF final, impressão A4 e envio por email.

Só há almoços **de segunda a sexta-feira**, nunca ao sábado nem ao domingo, e **nunca nos feriados**
(nacionais, calculados automaticamente, e os que a Administração acrescentar, como o feriado municipal).

> **Atualizações não apagam nada.** Os dados (contas, ementas, reservas, definições, fotografias de perfil) ficam em `data/`
> e a base de dados só é alterada acrescentando — nunca apagando. Antes de qualquer mudança de estrutura, a app faz uma cópia
> completa em `data/backups/`, e o instalador faz outra em `/var/backups/refeitorio` e confirma no fim que o número de contas,
> pedidos e ementas não diminuiu. Teste: `python tests/migration_test.py`.

---

## 0. Testar já no browser (neste computador, sem instalar nada no servidor)

1. Na pasta da aplicação, faça **duplo clique em `Testar no browser.bat`**
   (na primeira vez prepara o ambiente, 1–2 minutos; é preciso ter o Python 3.12 instalado).
2. O browser abre sozinho em **http://localhost:8000**. Se não abrir, escreva esse endereço no Chrome/Edge.
3. No ecrã de entrada há uma caixa **Modo de teste** com dois botões: *Entrar como colaborador* e *Entrar como cozinha*.
   Contas fictícias: colaborador `ana@exemplo.pt` / `demo1234` · cozinha `cozinha` / `demo` (ou `rui@exemplo.pt` / `demo1234`)
   · administração `administrador` / `demo` · administrador que também faz pedidos `admin@exemplo.pt` / `demo1234`
   (pode também criar contas novas).
4. Para ver os dois lados ao mesmo tempo, abra uma **janela anónima** (Ctrl+Shift+N) e entre lá com o outro perfil.
5. Para terminar, feche a janela preta. Os dados de teste recomeçam do zero a cada arranque e **nenhum email é enviado**
   (os PDFs dos pedidos ficam na pasta `data-demo/pdfs`).

Dica: para testar no telemóvel na mesma rede Wi-Fi, use `python main.py` com o `.env` preenchido
e abra `http://IP-DO-COMPUTADOR:8000` (a instalação como app no telemóvel só funciona com HTTPS — ver 3.5).

---

## 1. Arquitetura

| Camada | Tecnologia | Porquê |
|---|---|---|
| Backend / API | **Python 3.12 + FastAPI** (servidor Uvicorn) | rápido, simples de manter, validação automática |
| Base de dados | **SQLite** (ficheiro `data/refeitorio.db`, modo WAL) | zero manutenção; persistente através do volume Docker `./data` |
| PDF | **fpdf2** | biblioteca Python pura, sem dependências do sistema |
| Email | **smtplib** (biblioteca padrão do Python) | SSL direto (465) ou STARTTLS (587), configurado no `.env` |
| Frontend | HTML5 + CSS próprio + JavaScript simples (sem build) | mobile-first, botões grandes, funciona offline como PWA |
| PWA | `manifest.json`, service worker (`sw.js`), ícones Android/iPhone | instalável no ecrã principal |
| Implementação | Docker + docker-compose (+ Caddy opcional para HTTPS) | instala-se num LXC ou VM do Proxmox em minutos |

**Fluxo**

1. **Cozinha** entra com `ADMIN_USER`/`ADMIN_PASS` (do `.env`) → *Ementas* → escolhe a data (por omissão, o próximo dia com almoço) e publica a ementa:
   **2 pratos de Carne** (o 2.º é opcional), **1 de Peixe**, **1 Vegan** e **1 de Dieta** (todas as categorias obrigatórias).
   Só é possível publicar ementas de segunda a sexta-feira que não sejam feriado; ao escolher outro dia, a app explica porquê e sugere o próximo dia útil.
2. **Colaborador** cria conta (nome, email, palavra-passe) → vê a ementa de amanhã → toca no prato → *Confirmar escolha*.
   O servidor gera logo um **PDF do pedido** (nome, data da refeição, categoria, prato, hora do registo), guarda uma cópia em `data/pdfs/pedidos/` e envia-o por email para `KITCHEN_EMAIL`.
   Pode alterar ou cancelar até às 16h00 do dia útil anterior (salta fins de semana e feriados: almoço de segunda → sexta às 16h00; almoço a seguir a um feriado → dia útil antes do feriado); depois disso o servidor recusa e a app mostra: *"O prazo para pedidos e alterações encerrou às 16h00 de …"*. Na mesma hora a **lista de pedidos** do dia fica fechada e é **enviada automaticamente** por email à cozinha; às **17h00** desse dia sai **na impressora da rede predefinida** (só a lista do dia que fechou) (PDF organizado por prato, por empresa e nominal; também no separador *Lista de pedidos*, para imprimir em A4). Horas configuráveis no `.env` (`ORDER_DEADLINE_TIME=16:00`, `AUTO_PRINT_TIME=17:00`, `DEADLINE_WEEKDAYS_ONLY=true`, `AUTO_ORDERS_LIST=true`). (A regra é verificada **no servidor**, com o fuso horário de Lisboa.)
3. **No dia do almoço** o colaborador abre a app e toca no botão verde **CONFIRMAR O MEU ALMOÇO**.
4. **Cozinha** → *Confirmados hoje*: contadores Carne/Peixe/Vegan/Dieta/Total e listas (com a fotografia ou o emoji de cada pessoa) atualizadas a cada 5 segundos.
   Botões: **Gerar PDF final**, **Imprimir (A4)** (abre o diálogo de impressão com layout A4) e **Enviar PDF por email**.

### Três acessos

| Acesso | Como entra | O que faz |
|---|---|---|
| **Colaborador** | cria conta no ecrã inicial (ou é criado pela Administração) | indica a empresa (Nova Imagem, Showreel, Light Film, Contracampo ou Outro), escolhe o prato, altera/cancela até às 16h00 do dia útil anterior, confirma o almoço no dia; em **O meu perfil** põe uma **fotografia** ou um **emoji** |
| **Cozinha** | «Acesso da cozinha» com `ADMIN_USER`/`ADMIN_PASS` do `.env` **ou** com uma conta de cozinha criada pela Administração (email + palavra-passe), **que só fica ativa depois de a pessoa confirmar o email** no link que recebe | ementas, confirmados em tempo real, PDF final, impressão A4, email |
| **Administração** | link «Administração» com credenciais **confirmadas por email** (ou, opcionalmente, `SYSADMIN_USER`/`SYSADMIN_PASS` do `.env`) | tudo o que a cozinha faz **e ainda**: |

**Administradores também almoçam:** as contas de Administração (confirmadas por email) podem **pedir e confirmar as suas
refeições** com as mesmas credenciais — no separador **«🍽️ O meu almoço»** da Administração, ou entrando diretamente no ecrã
inicial (Entrar) com o email e a palavra-passe. As credenciais iniciais (`administrador`) não fazem pedidos.

**Convites (almoço para convidados):** em *Administração → Contas*, a opção **«👥 Pode fazer convites»** ativa,
conta a conta, o separador **«Convites»**. Aí o utilizador reserva almoço para convidados (nome + prato, até 10 por dia,
com o mesmo prazo das 16h00). Os convidados ficam registados na conta de quem convidou (com histórico); em cada convite escolhe-se a
empresa do convidado (Nova Imagem, Showreel, Light Film, Contracampo ou Outro — por omissão a de quem convida), e entram na lista da cozinha, nos totais, nos PDFs, no email das 16h00, na impressão das 17h00 e nas
Listas de refeições (como «Nome (convidado de …)»). No dia, ficam confirmados quando quem convidou confirma o almoço.
Desativar a opção impede novos convites; os que já estavam feitos mantêm-se.

**Contas da cozinha confirmadas por email:** ao criar uma conta do tipo «Cozinha» em *Administração → Contas*, a pessoa recebe
um email com um link (válido 48 h). Até o abrir, não consegue entrar; no ecrã «Acesso da cozinha» pode pedir um novo email.
As contas da cozinha que já existiam antes desta versão continuam a funcionar sem mudanças.

**Credenciais de Administração (confirmação por email)**
1. **Credenciais iniciais.** No primeiro arranque, o servidor gera uma palavra-passe inicial para o utilizador **`administrador`**.
   O instalador mostra-a no fim, e fica também no ficheiro `data/credenciais-iniciais.txt` e nos registos do servidor.
   Em alternativa, pode defini-la no `.env` em `SYSADMIN_PASS`.
2. Entre em «Administração» com essas credenciais. Aparece um aviso **«Está a usar as credenciais iniciais»**, com o botão
   **Criar a minha conta de Administração** (nome, empresa opcional, email e palavra-passe com pelo menos 8 caracteres).
3. A app envia para esse email um **link de confirmação**, válido 48 h. Até o abrir, a conta nova não consegue entrar, e no
   ecrã de entrada há a opção «Reenviar email de confirmação».
4. **Assim que o email é confirmado, as credenciais iniciais deixam de funcionar para sempre**: a sessão aberta com elas é
   terminada, o ficheiro é apagado e o aviso desaparece do ecrã de entrada. Daí em diante, novas contas de Administração são
   criadas em **Administração → Contas** (tipo «Administração»), e cada pessoa confirma o seu email da mesma forma.
5. **Perdeu o acesso?** Dentro do contentor, na pasta `/opt/showreel-refeitorio`:
   - no modo sem Docker: `runuser -u refeitorio -- .venv/bin/python main.py --repor-admin`;
   - no modo Docker: `docker compose exec refeitorio python main.py --repor-admin`.

   Estes comandos geram credenciais iniciais novas, que voltam a desaparecer quando uma conta de Administração confirmar o email.
6. O envio de email (SMTP) tem de estar configurado. Em `APP_URL` pode indicar o endereço público usado nos links
   (ex.: `https://refeitorio.empresa.pt`).

A **Administração** tem 5 separadores (e ainda «Painel da cozinha» e «O meu almoço»):
- **Listas de refeições** — escolhe um período (atalhos: hoje, amanhã, esta semana, próxima semana, este mês, mês passado),
  filtra por categoria, colaborador e presença; vê o resumo por dia, os totais por prato e o detalhe;
  imprime em A4, descarrega PDF ou Excel (CSV) e envia por email.
- **Contas** — cria, edita, desativa ou remove contas de **colaboradores** e de **cozinha**, e muda palavras-passe.
- **Contas de email** — define a **conta de envio** (SMTP, com atalhos para Microsoft 365 e Gmail; tem prioridade sobre o `.env`)
  e a **lista de emails que recebem**, escolhendo para cada um se recebe o PDF de cada pedido e/ou os relatórios e listas;
  envia um email de teste.
- **Impressora** — **impressoras da rede onde está o servidor**:
  - **Procurar impressoras** na rede do servidor (ex.: `192.168.1.0/24`) ou **adicionar pelo endereço IP**. A ligação pode ser
    **IPP** (porta 631, recomendada; lê o nome e o modelo e indica se a impressora aceita PDF) ou **RAW/JetDirect** (porta 9100).
  - Pode marcar uma impressora como **predefinida**, **imprimir uma página de teste** a partir do servidor, ou removê-la.
  - Opção **«Imprimir automaticamente a lista de pedidos às 17h00»** — ligada por omissão: os pedidos fecham às 16h00
    (a lista segue logo por email) e às 17h00 a lista **desse dia** sai sozinha na impressora predefinida.
    Listas atrasadas de outros dias nunca saem sozinhas na impressora.
  - A cozinha tem o botão **«🖨️ Impressora da rede»** em *Confirmados* e em *Lista de pedidos*: imprime diretamente, sem
    diálogo. Se houver várias impressoras, pergunta qual quer usar.
  - Continuam os testes feitos a partir do browser: página A4, PDF, talão de 80 mm e relatório real de hoje.
- **Feriados** — mostra os feriados nacionais do ano (Ano Novo, Sexta-feira Santa, Páscoa, 25 de Abril, 1 de Maio, Corpo de Deus,
  10 de Junho, 15 de Agosto, 5 de Outubro, 1 de Novembro, 1, 8 e 25 de Dezembro) e permite **acrescentar** outros dias sem almoços
  (feriado municipal — pode repetir todos os anos —, pontes, …) e a **terça-feira de Carnaval**.

  > A impressão direta envia o PDF tal como está. Use IPP sempre que possível. Pela porta 9100, só funciona em impressoras
  > que aceitam PDF diretamente; se a página de teste não sair, use IPP ou o botão «Imprimir (A4)», que abre o diálogo do browser.
  > No modo Docker, o servidor vê a rede interna do Docker: escreva à mão a rede da empresa no campo de procura.

Extras incluídos: reenvio do email de um pedido (separador *Reservas*, mostra o estado de cada envio), lista/remoção de colaboradores,
email de teste nas *Definições*, comprovativo PDF para o colaborador, proteção contra tentativas repetidas de login,
palavras-passe guardadas com PBKDF2-SHA256 e sessões em cookie `HttpOnly` assinado.

---

## 2. Árvore de diretórios

```
showreel-refeitorio/
├── Dockerfile                 imagem da aplicação
├── docker-compose.yml         serviço + volume persistente (+ Caddy HTTPS opcional)
├── Caddyfile                  configuração HTTPS (opcional)
├── .env.example               modelo de configuração (copiar para .env)
├── requirements.txt           bibliotecas Python
├── main.py                    ponto de entrada (servidor; --screenshot para fotografia de teste)
├── server/
│   ├── app.py                 API, regras de negócio, página de impressão A4
│   ├── config.py              leitura do .env
│   ├── db.py                  esquema SQLite e consultas
│   ├── sysadmin.py            Administração: contas, contas de email, listas, testes de impressora
│   ├── verify.py              confirmação por email das contas de Administração
│   ├── orderlist.py           lista de pedidos para a cozinha (fecha e envia sozinha no prazo)
│   ├── settings.py            conta de envio e emails de destino (app ou .env)
│   ├── security.py            palavras-passe, sessões, limite de tentativas
│   ├── timeutil.py            datas em português, feriados e prazo das 16h00 (dias úteis)
│   ├── pdfs.py                PDF do pedido e PDF final de confirmados
│   └── mailer.py              envio SMTP
├── static/
│   ├── index.html             página única da app
│   ├── manifest.json          manifesto PWA
│   ├── sw.js                  service worker
│   ├── css/styles.css         estilos (mobile-first)
│   ├── css/print.css          folha A4 para impressão
│   ├── js/app.js              toda a interface (colaborador + cozinha)
│   └── icons/                 ícones 192/512/maskable/apple-touch/favicon + SVG
├── tools/make_icons.py        regenera os ícones PNG
├── tests/smoke_test.py        teste de ponta a ponta (com SMTP falso)
├── instalar-proxmox.sh        instalador num só comando (Proxmox: cria/atualiza o contentor; VM: instala)
├── deploy/
│   └── instalar.sh            (usado pelo anterior, dentro do contentor/VM) Docker ou serviço, .env, cópias diárias
├── Criar pacote para Proxmox.bat   (Windows) cria dist/ com o pacote e o instalador (opção sem GitHub)
├── Testar no browser.bat           (Windows) modo de teste local
└── data/                      criado no arranque: refeitorio.db, secret.key, pdfs/  ← FAZER CÓPIA DE SEGURANÇA
```

### API (resumo)

| Método | Caminho | Quem |
|---|---|---|
| POST | `/api/auth/register`, `/api/auth/login`, `/api/auth/admin-login`, `/api/auth/logout` | todos |
| GET | `/api/me/overview` | colaborador |
| PUT / DELETE | `/api/orders/{AAAA-MM-DD}` (escolher/alterar · cancelar) | colaborador |
| POST | `/api/checkin` | colaborador |
| GET | `/api/me/orders/{data}/pdf` | colaborador |
| GET / PUT / DELETE | `/api/admin/menus/{data}` · GET `/api/admin/menus` | cozinha |
| GET | `/api/admin/day/{data}` (tempo real) | cozinha |
| GET | `/api/admin/report/{data}/pdf` · POST `/api/admin/report/{data}/email` | cozinha |
| GET | `/cozinha/imprimir?data=AAAA-MM-DD` (página A4 com diálogo de impressão) | cozinha |
| GET · POST | `/api/admin/orders-list[/{data}]` (+ `/pdf`) · `/api/admin/orders-list/{data}/email` · GET `/cozinha/lista-pedidos?data=` (A4) | cozinha |
| PUT | `/api/me/company` (empresa do colaborador) | colaborador |
| PUT / DELETE · PUT · GET | `/api/me/avatar` (fotografia) · `/api/me/emoji` · `/avatar/{id}` | colaborador / Administração |
| GET / POST / DELETE · PUT | `/api/sys/holidays[/{data}]` · `/api/sys/holidays/settings` (Carnaval) | Administração |
| POST | `/api/admin/orders/{id}/resend`, `/api/admin/test-email` | cozinha |
| GET / DELETE | `/api/admin/users[/{id}]` | cozinha |
| POST | `/api/auth/sysadmin-login` · `/api/auth/sysadmin-register` · `/api/auth/resend-confirmation` · GET `/api/auth/sysadmin-setup` | Administração |
| GET | `/confirmar-email?token=…` (link do email de confirmação) | todos |
| GET / POST / PUT / DELETE | `/api/sys/users[/{id}]` | Administração |
| GET · PUT · POST/PUT/DELETE · POST | `/api/sys/email` · `/api/sys/email/smtp` · `/api/sys/email/recipients[/{id}]` · `/api/sys/email/test` | Administração |
| GET · POST | `/api/sys/meals` (+ `/pdf`, `/csv`) · `/api/sys/meals/email` — filtros `de`, `ate`, `categoria`, `utilizador`, `estado` | Administração |
| GET | `/admin/imprimir-lista`, `/admin/teste-impressora?tipo=a4\|talao`, `/api/sys/printer-test.pdf` | Administração |

---

## 3. Guia rápido de instalação no Proxmox

### 3.0 Instalação automática num só comando (recomendado)

No Proxmox: *nó* → **Shell**, cole e carregue Enter:
```bash
bash -c "$(wget -qLO - https://github.com/kan0bi/showreel-refeitorio/raw/main/instalar-proxmox.sh)"
```
(a aplicação é descarregada do repositório público [kan0bi/showreel-refeitorio](https://github.com/kan0bi/showreel-refeitorio)).

O script `instalar-proxmox.sh` faz tudo sozinho:
1. **Instalação rápida** (predefinições, só carregar Enter) ou **avançada** (escolher tudo);
2. descarrega a aplicação e confirma que está completa **antes** de criar o que quer que seja;
3. cria o contentor **Debian 12** e instala a aplicação lá dentro;
4. se já existir um contentor com o refeitório, oferece **«Atualizar»** (faz cópia de segurança e mantém dados e `.env`).

Corrido dentro de uma **VM Debian/Ubuntu** (em vez do Proxmox), o mesmo comando instala ou atualiza a aplicação nessa máquina.

#### Repositório no GitHub
O código está em **https://github.com/kan0bi/showreel-refeitorio** (ramo `main`), e o instalador descarrega-o de lá.
Para publicar uma versão nova: envie as alterações para o ramo `main` (commit + push) e volte a correr o mesmo comando no
Proxmox → «Atualizar». As pastas `.venv`, `data`, `data-demo`, `dist` e `shots` e o ficheiro `.env` nunca são enviados (ver `.gitignore`).
Para usar outro repositório sem editar o script: `GITHUB_REPO=utilizador/repositorio bash instalar-proxmox.sh`.

> ⚠️ O repositório público fica visível para qualquer pessoa. Não contém palavras-passe (essas ficam só no `.env` do servidor),
> mas se preferir privacidade use a opção sem GitHub.

#### Sem GitHub (ficheiros copiados à mão)
1. No Windows, faça duplo clique em **`Criar pacote para Proxmox.bat`** → cria em `dist/` os ficheiros
   `showreel-refeitorio.tar.gz` e `instalar-proxmox.sh`.
2. Copie os dois para `/root/` do Proxmox (WinSCP, ou `scp dist\* root@IP-DO-PROXMOX:/root/`).
3. No Shell do Proxmox: `cd /root && bash instalar-proxmox.sh` (usa automaticamente o pacote que está ao lado).

Também pode indicar qualquer origem com `SOURCE=`: um link `.tar.gz` do vosso servidor web, `utilizador/repositório` ou um ficheiro local,
por exemplo `SOURCE=https://intranet.empresa.pt/showreel-refeitorio.tar.gz bash instalar-proxmox.sh`.

#### Perguntas da instalação avançada

| Pergunta | Predefinição |
|---|---|
| Número do contentor (CT ID) | o próximo livre |
| Nome, vCPU, RAM, disco | `refeitorio`, 2, 1024 MB, 8 GB |
| Armazenamento | o primeiro disponível (ex.: `local-lvm`) |
| Rede | `vmbr0`, `dhcp` ou IP fixo `192.168.1.50/24` + gateway, VLAN opcional |
| Palavra-passe do root do contentor | gerada automaticamente |
| Modo | 1) Docker (recomendado) · 2) Sem Docker (serviço do sistema) |

Depois cria um contentor **Debian 12** (sem privilégios, com *nesting* e *keyctl* para o Docker, arranque automático,
fuso horário de Lisboa), copia a aplicação e corre lá dentro o **instalador**, que pergunta:
porta (8080), utilizador/palavra-passe da cozinha, endereço público (`APP_URL`), servidor de email (SMTP) e email da cozinha.
No fim mostra o endereço a abrir no browser, por exemplo `http://192.168.1.50:8080`.

O instalador também:
- gera a chave secreta das sessões e grava tudo em `/opt/showreel-refeitorio/.env` (só o root pode ler);
- verifica que a aplicação responde antes de terminar;
- agenda **cópias de segurança diárias** às 02h30 em `/var/backups/refeitorio` (guarda 30 dias;
  manual: `refeitorio-backup`).

**Atualizar para uma versão nova:** volte a correr o mesmo comando no Proxmox e escolha **«Atualizar»**
(ou, dentro do contentor, `bash /opt/showreel-refeitorio/instalar-proxmox.sh`). Faz uma cópia de segurança,
copia os ficheiros novos e reinicia a aplicação; os dados e o `.env` são mantidos. Em pormenor:
1. copia a base de dados para `/var/backups/refeitorio/antes-da-atualizacao-<data>.db` (se a cópia falhar, a atualização é cancelada);
2. substitui só os ficheiros da aplicação — a pasta `data/` e o `.env` nunca são tocados;
3. no arranque, a app atualiza a estrutura da base de dados só acrescentando (com outra cópia em `data/backups/`);
4. no fim confirma que o número de contas, pedidos e ementas não diminuiu e mostra-o no ecrã.

Se o `.env` ainda tiver as horas de uma versão anterior (`ORDER_DEADLINE_TIME=14:30`, `15:00` ou `15:30`; `AUTO_PRINT_TIME=15:00` ou `15:30`), a atualização muda-as para `16:00` e `17:00`; os convites do próprio dia e os jantares de convidados (`SAME_DAY_GUESTS_TIME`, `DINNER_GUESTS_TIME`) passam de `14:30` para `16:00`
(qualquer outro valor que tenha escolhido é mantido).

**Mudar a configuração depois:** dentro do contentor (`pct enter <CT ID>`):
`bash /opt/showreel-refeitorio/deploy/instalar.sh --reconfigurar`. Para correr sem Docker: `MODE=nativo` antes do comando.

> Se o Docker não arrancar dentro do contentor (acontece em alguns armazenamentos ZFS antigos), volte a correr o instalador
> com `MODE=nativo` — a aplicação passa a correr como serviço `refeitorio` (`systemctl status refeitorio`).

As secções 3.1 a 3.4 abaixo descrevem a instalação **manual**, passo a passo, para quem preferir não usar o script.

### 3.1 Criar o contentor (LXC) — manual
1. Proxmox → **Create CT**: modelo **Debian 12**, 1 vCPU, 1 GB RAM, 8 GB disco, rede com IP fixo (ex.: `192.168.1.50/24`).
2. Separador **Options → Features**: ativar **nesting** e **keyctl** (necessário para Docker dentro de LXC).
   *(Alternativa: uma VM Debian 12 — os passos seguintes são iguais.)*
3. Arranque o CT e abra a **Console**.

### 3.2 Instalar o Docker
```bash
apt update && apt install -y curl ca-certificates
curl -fsSL https://get.docker.com | sh
docker compose version     # deve mostrar a versão
```

### 3.3 Copiar a aplicação
Copie esta pasta para o servidor, por exemplo para `/opt/showreel-refeitorio`
(com WinSCP, `scp -r` ou `git clone`).
```bash
cd /opt/showreel-refeitorio
cp .env.example .env
nano .env        # preencha ADMIN_PASS, SMTP_*, KITCHEN_EMAIL (e APP_URL se tiver domínio) (Ctrl+O para gravar, Ctrl+X para sair)
```

### 3.4 Arrancar
```bash
docker compose up -d --build
docker compose logs -f          # ver o arranque (Ctrl+C para sair dos registos)
```
Abra no browser: **http://IP-DO-SERVIDOR:8080** (ex.: `http://192.168.1.50:8080`).
- Colaboradores: *Criar conta*.
- Cozinha: link **Acesso da cozinha** (utilizador/palavra-passe do `.env`).
- Teste o email em **Cozinha → Definições → Enviar email de teste**.

### 3.5 HTTPS (necessário para instalar no telemóvel)
Os telemóveis só instalam uma PWA servida por **HTTPS**. Escolha uma opção:

- **A) Domínio próprio** (ex.: `refeitorio.empresa.pt` a apontar para o IP público, portas 80/443 reencaminhadas):
  defina `APP_DOMAIN` e `COOKIE_SECURE=true` no `.env` e arranque com
  `docker compose --profile https up -d --build` — o Caddy obtém o certificado sozinho.
- **B) Só rede interna**: descomente `tls internal` no `Caddyfile`, arranque com o perfil `https`
  e instale nos telemóveis o certificado raiz do Caddy
  (`docker compose cp caddy:/data/caddy/pki/authorities/local/root.crt ./root.crt`).
- **C) Proxy já existente** (Nginx Proxy Manager, Traefik, Cloudflare Tunnel): aponte-o para `http://IP-DO-SERVIDOR:8080`
  e ponha `COOKIE_SECURE=true`.

### 3.6 Instalar a app no telemóvel
- **Android (Chrome)**: abrir o endereço → menu ⋮ → **Instalar aplicação** (ou botão *Instalar app* no rodapé).
- **iPhone (Safari)**: abrir o endereço → **Partilhar** → **Adicionar ao ecrã principal**.

### 3.7 Manutenção
| Tarefa | Comando |
|---|---|
| Ver estado | `docker compose ps` |
| Reiniciar após alterar o `.env` | `docker compose up -d` |
| Atualizar a aplicação (novos ficheiros) | `docker compose up -d --build` |
| Cópia de segurança | `tar czf backup-$(date +%F).tgz data .env` (ou backup do CT no Proxmox) |
| Restaurar | parar (`docker compose down`), repor a pasta `data`, `docker compose up -d` |

Os dados ficam todos em `./data` — reiniciar ou reconstruir o contentor **não** apaga nada.

### 3.8 Problemas comuns
- **Erro do Docker no contentor LXC** — `OCI runtime create failed … open sysctl net.ipv4.ip_unprivileged_port_start file:
  reopen fd 8: permission denied`: é um problema conhecido das versões recentes do Docker (runc/containerd) dentro de
  contentores LXC sem privilégios do Proxmox. O instalador agora **testa o Docker antes de o usar** e, se ele não conseguir
  correr contentores, **muda sozinho para o modo sem Docker** (serviço `refeitorio`), que funciona exatamente igual.
  Se a instalação parou com este erro numa versão anterior do instalador: volte a correr o comando de instalação no Proxmox
  e escolha **«Atualizar»** para o contentor criado — os dados e o `.env` são mantidos.
  Para ver o estado no modo sem Docker: `systemctl status refeitorio` e `journalctl -u refeitorio -f`.
- **Emails não chegam**: *Cozinha → Reservas* mostra o estado e o erro de cada envio; veja também `docker compose logs`.
  Microsoft 365/Gmail exigem SMTP autenticado ativo na conta / palavra-passe de aplicação.
  Sem SMTP configurado, os PDFs continuam a ser guardados em `data/pdfs/`.
- **Hora errada no prazo**: confirme `APP_TIMEZONE=Europe/Lisbon`.
- **Não aparece "Instalar"**: a app tem de estar em HTTPS (ver 3.5).

---

## 4. Desenvolvimento local (sem Docker)
```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt   # Windows: .venv\Scripts\pip
cp .env.example .env
python main.py                    # http://localhost:8000
python tests/smoke_test.py        # teste completo do fluxo
python tests/migration_test.py    # atualização de uma base de dados antiga sem perder dados
python tests/holidays_test.py     # feriados acrescentados/removidos com várias consultas ao mesmo tempo
python main.py --screenshot ecra.png [--perfil admin] [--size 520x900]
```
