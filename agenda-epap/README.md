# Consultas EPAP

Agenda de consultas com registo dos valores recebidos, em Google Apps Script. As consultas vêm em direto do Google Agenda; a agenda é comum a todos e os valores ficam numa planilha Google por cada conta de valores.

**Este repositório é público:** não guardar aqui e-mails, nomes de pacientes nem o link da planilha.

## Instalar (uma vez, num computador)

1. Entrar em https://script.google.com com a conta da primeira pessoa de `PESSOAS` e criar um **Novo projeto**.
2. Apagar o que está em `Código.gs` e colar o `Codigo.gs`, com os nomes e e-mails reais em `PESSOAS`. Quem tem a mesma `conta` partilha os valores; contas diferentes não veem os valores umas das outras.
3. Em **+ > HTML**, criar um arquivo chamado `Index`, apagar o conteúdo e colar o `Index.html`. Salvar.
4. Escolher a função `configurar` no topo, clicar em **Executar** e autorizar. O Google avisa que o app não foi verificado, porque é um app próprio: **Avançado > Acessar**.
5. **Implantar > Nova implantação > App da Web**:
   - Executar como: **Usuário que acessa o app da Web**
   - Quem pode acessar: **Qualquer pessoa com uma Conta do Google** (o código recusa quem não está em `PESSOAS`)
6. Abrir o link em cada celular, autorizar uma vez em cada conta e adicionar à tela de início.

Todas as contas precisam de ver a agenda. Para marcar consultas, precisam também da permissão "Fazer alterações nos eventos".

Depois de mudar o código: executar `configurar` de novo (não apaga nada; cria colunas e abas novas) e **Implantar > Gerenciar implantações > Editar > Nova versão** (o link continua o mesmo).

## Como funciona

- A página lê a agenda ao abrir, ao voltar para ela e a cada minuto.
- Cada valor fica ligado ao evento: mudar a hora da consulta não perde o pagamento.
- Anular um recebimento não apaga a linha; ela fica marcada na planilha. A aba `Historico` guarda quem fez cada alteração.
- Tratamentos pagos em partes são fichas sem evento na agenda (chave `trat:...`).
- As mensagens abrem no WhatsApp com o texto pronto (`wa.me`); o envio é sempre confirmado por quem abriu. Envio automático exigiria a API paga do WhatsApp Business.
- "Corrigir nome" muda só a ficha daquela consulta, não o Google Agenda.
- `Consulta Nome - detalhe` aparece como nome e detalhe. Os totais por paciente juntam os nomes iguais.

## Segurança

- Cada conta de valores tem a sua planilha, criada no primeiro acesso no Google Drive de quem entra e partilhada só com quem tem a mesma `conta`. O que separa os valores é a permissão do Google, não só o ecrã. Quem edita o projeto pode mudar o código: não dar acesso de edição a mais ninguém.
- Login: a conta Google identifica a pessoa e um PIN de 6 números abre a sessão. Depois de 5 erros fica bloqueado 15 minutos; sem uso, a página bloqueia em 5.
- Os dados só saem por `pedir()`, que exige conta autorizada e sessão. Ações novas: função com `_` no fim, registada em `pedir()`. Qualquer função sem `_` pode ser chamada pela página e tem de começar por `exigirAcesso_()`.
- PIN esquecido: outra pessoa repõe no app (isso não lhe mostra os valores). Se todas esquecerem, criar em **Configurações do projeto > Propriedades do script** a propriedade `REPOR_<email em minúsculas>` com o valor `sim`.
- A foto de cada pessoa vai em `PESSOAS` (`foto`), só na cópia instalada, nunca no repositório.
- O app corre com a conta de quem o abre: além da lista `PESSOAS`, o próprio Google exige acesso à planilha e à agenda.
- Tudo o que vem da agenda ou da planilha passa por `esc()` antes de entrar no HTML.
- Não publicar com "Executar como: Eu": isso retira a segunda barreira.
