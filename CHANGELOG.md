# Histórico de versões — Grupo Nova Imagem Refeitório

A versão da app aparece no rodapé, em «O meu perfil» e nas Definições da cozinha
(e em `/healthz`). Está definida em `server/version.py`; cada versão publicada tem
uma etiqueta no GitHub (`vX.Y.Z`).

## v1.0.1 — 7 de dezembro de 2026

- **Convites com empresa:** em cada convite escolhe-se a empresa do convidado (Nova Imagem, Showreel ou
  Light Film; por omissão a de quem convida), e pode ser mudada até ao prazo. O convidado continua
  associado à conta de quem convidou, mas conta para a empresa escolhida nas tabelas por empresa, totais,
  PDFs, lista das 15h00 e Listas de refeições (incluindo o filtro por empresa).
- Base de dados: só acrescenta a empresa aos convidados (com cópia de segurança antes de atualizar).

## v1.0.0 — 7 de dezembro de 2026

Primeira versão estável.

- **Reservas de almoço:** só de segunda a sexta-feira, nunca ao fim de semana nem nos feriados
  (nacionais + os acrescentados na Administração, incluindo a terça-feira de Carnaval).
- **Prazo:** pedidos e alterações até às 15h00 do dia útil anterior; nessa hora a lista de pedidos
  fecha e segue por email. Às 15h30 a lista desse dia sai sozinha na impressora da rede (uma só vez).
- **Ementa:** Carne vermelha, Carne branca, Peixe, Vegan e Dieta; caixas de totais com uma cor para cada.
- **Contas:** colaboradores; cozinha e Administração com confirmação por email. A Administração também
  pede refeições e entra na área da Cozinha com as mesmas credenciais.
- **Convites:** a Administração ativa, conta a conta, o separador «Convites», onde o utilizador pede almoço
  para convidados (visitas, clientes…). Os convidados ficam registados na conta de quem convidou, contam
  para a sua empresa, aparecem na lista da cozinha, nos totais, nos PDFs e nas Listas de refeições, e ficam
  confirmados quando quem convidou confirma o almoço.
- **Perfil:** fotografia ou emoji.
- **Instalar a app:** Android, iPhone/iPad e Windows (PWA), com ícone do Grupo Nova Imagem.
- **Imagem:** logótipo do Grupo Nova Imagem na app, nos impressos (A4, PDF, talão de 80 mm) e nos emails.
- **Atualizações sem perda de dados:** cópia de segurança antes de atualizar, a base de dados só é
  alterada acrescentando, e o instalador confirma no fim que contas, pedidos e ementas se mantêm.
