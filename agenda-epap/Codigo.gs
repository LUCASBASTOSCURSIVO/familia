/**
 * Consultas EPAP: agenda + valores recebidos.
 *
 * As consultas são lidas em direto do Google Agenda; os valores ficam numa
 * planilha Google por cada conta de valores. O app roda com a conta de quem o
 * abre: só entra quem está em PESSOAS, e o próprio Google só deixa ler a
 * planilha a quem a tem partilhada.
 */
// conta: quem tem o mesmo nome aqui partilha os valores; contas diferentes têm
// planilhas diferentes. A agenda é a mesma para todos. Sem e-mail, não aparece.
// foto é opcional: imagem quadrada pequena em data:image/jpeg;base64,...
var PESSOAS = [
  { nome: 'Pessoa 1', email: 'PRIMEIRO_EMAIL@gmail.com', conta: 'medico1', foto: '' },
  { nome: 'Pessoa 2', email: 'SEGUNDO_EMAIL@gmail.com', conta: 'medico1', foto: '' },
  { nome: 'Pessoa 3', email: 'TERCEIRO_EMAIL@gmail.com', conta: 'medico2', foto: '' }
];
var NOME_AGENDA = 'Consultas EPAP';
var FUSO = 'Europe/Lisbon';

var ABAS = {
  Consultas: ['chave', 'paciente', 'data', 'valor', 'estado', 'por', 'em', 'descricao'],
  Pagamentos: ['id', 'chave', 'paciente', 'data', 'valor', 'forma', 'nota', 'por', 'em', 'anulado'],
  Historico: ['em', 'por', 'acao', 'paciente', 'detalhe'],
  Contactos: ['chave', 'paciente', 'telefone', 'por', 'em'],
  Mensagens: ['chave', 'paciente', 'por', 'em'],
  Config: ['chave', 'texto']
};
var ESTADOS = ['', 'isento', 'faltou', 'ignorar', 'outro'];
var FORMAS = ['Dinheiro', 'MB WAY', 'Transferência IBAN', 'Multibanco', 'Cartão', 'Outro'];

/** Executar UMA vez no editor. Repetir não apaga nada. */
function configurar() {
  exigirAcesso_(); // esta função também é acessível a partir da página
  var agendas = CalendarApp.getCalendarsByName(NOME_AGENDA);
  if (agendas.length !== 1) {
    throw new Error('Encontrei ' + agendas.length + ' agendas com o nome "' + NOME_AGENDA + '" nesta conta. É preciso haver exatamente uma.');
  }
  var props = PropertiesService.getScriptProperties();
  props.setProperty('AGENDA', agendas[0].getId());
  Logger.log('Tudo pronto. Planilha: ' + prepararPlanilha_().getUrl());
}

/**
 * Cria (ou atualiza) a planilha da conta de valores de quem está a usar o app.
 * É criada na conta Google dessa pessoa e partilhada só com quem tem a mesma
 * conta de valores; as outras pessoas do app não a conseguem abrir.
 */
function prepararPlanilha_() {
  var props = PropertiesService.getScriptProperties(), minha = eu_();
  var id = props.getProperty(chavePlanilha_());
  var ss = id ? SpreadsheetApp.openById(id) : SpreadsheetApp.create('Consultas EPAP - valores');
  ss.setSpreadsheetTimeZone(FUSO);
  Object.keys(ABAS).forEach(function (nome) {
    var aba = ss.getSheetByName(nome) || ss.insertSheet(nome);
    if (aba.getLastRow() === 0) {
      var cab = ABAS[nome];
      // Tudo como texto (datas e títulos não são convertidos), exceto o valor.
      aba.getRange(1, 1, aba.getMaxRows(), cab.length).setNumberFormat('@');
      if (cab.indexOf('valor') >= 0) aba.getRange(2, cab.indexOf('valor') + 1, aba.getMaxRows() - 1, 1).setNumberFormat('0.00');
      aba.setFrozenRows(1);
    }
    // Fora do "if": quem já usava uma versão anterior recebe as colunas novas.
    aba.getRange(1, 1, 1, ABAS[nome].length).setValues([ABAS[nome]]).setFontWeight('bold');
  });
  PESSOAS.forEach(function (p) {
    if (p.email && p.conta === minha.conta && p !== minha) ss.addEditor(p.email);
  });
  props.setProperty(chavePlanilha_(), ss.getId());
  return ss;
}

/* A primeira conta usa a chave das versões anteriores, para não perder dados. */
function chavePlanilha_() {
  var conta = eu_().conta;
  return conta === PESSOAS[0].conta ? 'PLANILHA' : 'PLANILHA_' + conta;
}

function doGet() {
  if (!autorizado_()) {
    return HtmlService.createHtmlOutput('<p style="font:18px sans-serif;padding:24px">Esta conta Google não tem acesso a este aplicativo.</p>');
  }
  return HtmlService.createHtmlOutputFromFile('Index')
    .setTitle('Consultas EPAP')
    .addMetaTag('viewport', 'width=device-width, initial-scale=1, viewport-fit=cover');
}

/* ---------- Login ----------
 * Duas barreiras: a conta Google diz quem é a pessoa; o PIN protege o app se
 * alguém pegar no aparelho dela. O PIN fica cifrado nas propriedades privadas
 * de cada conta, que a outra pessoa não consegue ler. */
var SESSAO_SEGUNDOS = 6 * 3600; // máximo que o Google guarda em cache
var TENTATIVAS = 5;
var BLOQUEIO_MIN = 15;

function perfil() {
  exigirAcesso_();
  return JSON.stringify({
    eu: emailAtual_(),
    temPin: !!pinGuardado_(),
    pessoas: PESSOAS.filter(function (p) { return p.email; }).map(function (p) {
      return { nome: p.nome, email: p.email.toLowerCase(), foto: p.foto || '', comigo: p.conta === eu_().conta };
    })
  });
}

/** Primeiro acesso: só funciona enquanto a conta não tem PIN. */
function criarPin(pin) {
  exigirAcesso_();
  return comTravaMinha_(function () {
    if (pinGuardado_()) throw new Error('Esta conta já tem PIN.');
    guardarPin_(pin);
    return abrirSessao_();
  });
}

function entrar(pin) {
  exigirAcesso_();
  return comTravaMinha_(function () { conferirPin_(pin); return abrirSessao_(); });
}

function sair(token) {
  exigirAcesso_();
  CacheService.getUserCache().remove(chaveSessao_(token));
  return '{}';
}

/** Única porta para os dados: exige conta autorizada e sessão aberta com PIN. */
function pedir(token, nome, args) {
  exigirAcesso_();
  exigirSessao_(token);
  var acoes = {
    carregar: carregar_, guardar: guardar_, corrigir: corrigir_, anular: anular_, remarcar: remarcar_, marcar: marcar_,
    guardarTelefone: guardarTelefone_, mensagemAberta: mensagemAberta_, guardarModelo: guardarModelo_,
    trocarPin: trocarPin_, reporPin: reporPin_
  };
  if (!Object.prototype.hasOwnProperty.call(acoes, nome) || !Array.isArray(args)) throw new Error('Pedido inválido.');
  // Primeiro acesso desta conta de valores: cria a planilha dela.
  if (!PropertiesService.getScriptProperties().getProperty(chavePlanilha_())) {
    prop_('AGENDA');
    comTrava_(function () { if (!PropertiesService.getScriptProperties().getProperty(chavePlanilha_())) prepararPlanilha_(); });
  }
  return acoes[nome].apply(null, args);
}

function trocarPin_(atual, novo) {
  return comTravaMinha_(function () { conferirPin_(atual); guardarPin_(novo); return abrirSessao_(); });
}

/** Quem esqueceu o PIN pede à outra pessoa: no acesso seguinte cria um novo. */
function reporPin_(email) {
  var p = PESSOAS.filter(function (x) { return x.email.toLowerCase() === email; })[0];
  if (!email || !p || email === emailAtual_()) throw new Error('Pessoa inválida.');
  PropertiesService.getScriptProperties().setProperty('REPOR_' + email, 'sim');
  comTrava_(function () { registar_('Repôs o PIN', p.nome, ''); });
  return '{}';
}

/** "sal:resumo" do PIN desta conta, ou null. Aplica uma reposição pendente. */
function pinGuardado_() {
  var minhas = PropertiesService.getUserProperties();
  var doApp = PropertiesService.getScriptProperties();
  var pedido = 'REPOR_' + emailAtual_();
  if (doApp.getProperty(pedido)) {
    minhas.deleteProperty('PIN');
    minhas.deleteProperty('FALHAS');
    doApp.deleteProperty(pedido);
  }
  return minhas.getProperty('PIN');
}

function guardarPin_(pin) {
  if (typeof pin !== 'string' || !/^\d{6}$/.test(pin)) throw new Error('O PIN tem de ter 6 números.');
  if (/^(\d)\1+$/.test(pin) || '01234567890'.indexOf(pin) >= 0 || '09876543210'.indexOf(pin) >= 0) throw new Error('Esse PIN é fácil de adivinhar. Escolha outro.');
  var sal = Utilities.getUuid();
  PropertiesService.getUserProperties().setProperty('PIN', sal + ':' + resumo_(sal + pin));
}

function conferirPin_(pin) {
  var minhas = PropertiesService.getUserProperties();
  var guardado = pinGuardado_();
  if (!guardado) throw new Error('Crie primeiro o seu PIN.');
  var f = JSON.parse(minhas.getProperty('FALHAS') || '{"n":0,"ate":0}');
  if (f.ate > Date.now()) throw new Error('PIN bloqueado até às ' + Utilities.formatDate(new Date(f.ate), FUSO, 'HH:mm') + '.');
  var partes = guardado.split(':');
  if (resumo_(partes[0] + pin) === partes[1]) {
    minhas.deleteProperty('FALHAS');
    return;
  }
  f = f.n + 1 >= TENTATIVAS ? { n: 0, ate: Date.now() + BLOQUEIO_MIN * 60000 } : { n: f.n + 1, ate: 0 };
  minhas.setProperty('FALHAS', JSON.stringify(f));
  if (f.ate) throw new Error('PIN errado ' + TENTATIVAS + ' vezes. Bloqueado por ' + BLOQUEIO_MIN + ' minutos.');
  var resta = TENTATIVAS - f.n;
  throw new Error('PIN errado. ' + (resta === 1 ? 'Resta 1 tentativa.' : 'Restam ' + resta + ' tentativas.'));
}

/* A sessão guarda o sal do PIN: trocar ou repor o PIN fecha as outras sessões. */
function abrirSessao_() {
  var token = Utilities.getUuid() + Utilities.getUuid();
  CacheService.getUserCache().put(chaveSessao_(token), pinGuardado_().split(':')[0], SESSAO_SEGUNDOS);
  return JSON.stringify({ token: token });
}

function exigirSessao_(token) {
  var cache = CacheService.getUserCache(), chave = chaveSessao_(token);
  var sal = cache.get(chave), guardado = pinGuardado_();
  if (!sal || !guardado || guardado.split(':')[0] !== sal) throw new Error('SESSAO_FECHADA');
  cache.put(chave, sal, SESSAO_SEGUNDOS);
}

function chaveSessao_(token) { return 'sessao_' + resumo_(String(token)); }

function resumo_(t) { return Utilities.base64Encode(Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_256, t)); }

function comTravaMinha_(fn) {
  var trava = LockService.getUserLock();
  if (!trava.tryLock(10000)) throw new Error('O app está ocupado. Tente de novo.');
  try { return fn(); } finally { trava.releaseLock(); }
}

/* ---------- Ações, chamadas só através de pedir() (devolvem JSON) ---------- */

/** Consultas entre duas datas (AAAA-MM-DD, inclusive) e todos os valores. */
function carregar_(de, ate) {
  exigirAcesso_();
  var fim = data_(ate, '00:00');
  fim.setTime(fim.getTime() + 36 * 3600 * 1000); // cobre o dia todo, mesmo com mudança de hora
  var eventos = agenda_().getEvents(data_(de, '00:00'), fim).map(function (ev) {
    var diaTodo = ev.isAllDayEvent();
    var ini = diaTodo ? ev.getAllDayStartDate() : ev.getStartTime();
    // getAllDayStartDate usa o fuso do projeto; os outros horários usam FUSO.
    var fuso = diaTodo ? Session.getScriptTimeZone() : FUSO;
    return {
      repete: ev.isRecurringEvent(),
      chave: ev.isRecurringEvent() ? ev.getId() + '@' + ini.toISOString() : ev.getId(),
      titulo: ev.getTitle(),
      data: Utilities.formatDate(ini, fuso, 'yyyy-MM-dd'),
      hora: diaTodo ? '' : Utilities.formatDate(ini, FUSO, 'HH:mm'),
      fim: diaTodo ? '' : Utilities.formatDate(ev.getEndTime(), FUSO, 'HH:mm'),
      local: ev.getLocation() || ''
    };
  }).filter(function (e) { return e.data >= de && e.data <= ate; });
  return JSON.stringify({ eventos: eventos, valores: valores_() });
}

/** Guarda valor/estado da consulta e, se vier, um novo recebimento. */
function guardar_(texto) {
  exigirAcesso_();
  var p = objeto_(texto);
  p.chave = texto_(p.chave, 500, 'Consulta');
  p.paciente = texto_(p.paciente, 300, 'Nome');
  data_(p.data, '00:00');
  if (ESTADOS.indexOf(p.estado) < 0) throw new Error('Estado inválido.');
  var valor = p.valor === null ? '' : dinheiro_(p.valor, 0);
  var r = p.pagamento ? recebimento_(p.pagamento) : null;
  return comTrava_(function () {
    var eu = emailAtual_(), agora = agora_();
    gravar_('Consultas', { chave: p.chave, paciente: p.paciente, data: p.data, valor: valor, estado: p.estado, por: eu, em: agora, descricao: String(p.descricao || '').slice(0, 200) });
    // O id vem da página: repetir o envio não duplica o recebimento.
    if (r && linha_('Pagamentos', r.id) < 0) {
      gravar_('Pagamentos', { id: r.id, chave: p.chave, paciente: p.paciente, data: r.data, valor: r.valor, forma: r.forma, nota: r.nota, por: eu, em: agora, anulado: '' });
      registar_('Recebeu', p.paciente, r.valor.toFixed(2) + ' €, ' + r.forma);
    } else if (!r) {
      registar_({ '': 'Definiu valor', isento: 'Sem cobrança', faltou: 'Marcou falta', ignorar: 'Ocultou', outro: 'De outro médico' }[p.estado], p.paciente, valor === '' ? p.data : valor.toFixed(2) + ' €, ' + p.data);
    }
    return JSON.stringify(valores_());
  });
}

/** Corrige um recebimento; o valor anterior fica no histórico. */
function corrigir_(texto) {
  exigirAcesso_();
  var r = recebimento_(objeto_(texto));
  return comTrava_(function () {
    var antigo = ler_('Pagamentos').filter(function (x) { return x.id === r.id && !x.anulado; })[0];
    if (!antigo) throw new Error('Recebimento não encontrado.');
    var antes = Number(antigo.valor).toFixed(2) + ' €, ' + antigo.forma + ', ' + antigo.data;
    ['data', 'valor', 'forma', 'nota'].forEach(function (c) { antigo[c] = r[c]; });
    gravar_('Pagamentos', antigo);
    registar_('Corrigiu', antigo.paciente, 'de ' + antes + ' para ' + r.valor.toFixed(2) + ' €, ' + r.forma + ', ' + r.data);
    return JSON.stringify(valores_());
  });
}

/** Anula (ou repõe) um recebimento. A linha continua na planilha. */
function anular_(id, sim) {
  exigirAcesso_();
  return comTrava_(function () {
    var r = ler_('Pagamentos').filter(function (x) { return x.id === id; })[0];
    if (!r) throw new Error('Recebimento não encontrado.');
    r.anulado = sim ? 'sim, por ' + emailAtual_() + ' em ' + agora_() : '';
    gravar_('Pagamentos', r);
    registar_(sim ? 'Anulou' : 'Repôs', r.paciente, Number(r.valor).toFixed(2) + ' €, ' + r.forma);
    return JSON.stringify(valores_());
  });
}

/** Muda o dia e a hora no Google Agenda, mantendo a duração. */
function remarcar_(chave, dia, hora) {
  exigirAcesso_();
  var ini = data_(dia, hora);
  var ev = agenda_().getEventById(chave);
  if (!ev) throw new Error('Esta consulta já não está na agenda.');
  if (ev.isRecurringEvent()) throw new Error('Consultas repetidas só podem ser remarcadas no Google Agenda.');
  var dura = ev.getEndTime().getTime() - ev.getStartTime().getTime();
  naAgenda_(function () { ev.setTime(ini, new Date(ini.getTime() + dura)); });
  return comTrava_(function () {
    var c = ler_('Consultas').filter(function (x) { return x.chave === chave; })[0];
    if (c) { c.data = dia; gravar_('Consultas', c); }
    registar_('Remarcou', ev.getTitle(), 'para ' + dia + ' ' + hora);
    return JSON.stringify(valores_());
  });
}

/** Guarda o telefone de um paciente, só dígitos e com indicativo do país. */
function guardarTelefone_(chave, paciente, telefone) {
  exigirAcesso_();
  chave = texto_(chave, 300, 'Paciente');
  paciente = texto_(paciente, 300, 'Nome');
  if (!/^(\d{8,15})?$/.test(telefone)) throw new Error('Telefone inválido.');
  return comTrava_(function () {
    gravar_('Contactos', { chave: chave, paciente: paciente, telefone: telefone, por: emailAtual_(), em: agora_() });
    return JSON.stringify(valores_());
  });
}

/** Regista que a conversa foi aberta; o envio em si é feito no WhatsApp. */
function mensagemAberta_(chave, paciente) {
  exigirAcesso_();
  chave = texto_(chave, 600, 'Consulta');
  paciente = texto_(paciente, 300, 'Nome');
  return comTrava_(function () {
    gravar_('Mensagens', { chave: chave, paciente: paciente, por: emailAtual_(), em: agora_() });
    return JSON.stringify(valores_());
  });
}

/** Muda o texto usado nas mensagens, para esta conta de valores. */
function guardarModelo_(texto) {
  exigirAcesso_();
  texto = String(texto).trim();
  if (!texto || texto.length > 1000) throw new Error('Escreva uma mensagem com até 1000 letras.');
  return comTrava_(function () {
    gravar_('Config', { chave: 'mensagem', texto: texto });
    return JSON.stringify(valores_());
  });
}

/** Marca uma consulta nova no Google Agenda. */
function marcar_(texto) {
  exigirAcesso_();
  var p = objeto_(texto);
  var nome = String(p.nome || '').trim().slice(0, 200);
  var min = Number(p.duracao);
  if (!nome) throw new Error('Escreva o nome do paciente.');
  if (!(min >= 5 && min <= 600)) throw new Error('Duração inválida.');
  var ini = data_(p.data, p.hora);
  var titulo = 'Consulta ' + nome + (p.nota ? ' - ' + String(p.nota).trim().slice(0, 200) : '');
  var agenda = agenda_();
  naAgenda_(function () {
    agenda.createEvent(titulo, ini, new Date(ini.getTime() + min * 60000), { location: String(p.local || '').slice(0, 300) });
  });
  comTrava_(function () { registar_('Marcou', nome, p.data + ' ' + p.hora); });
  return '{}';
}

/* ---------- Internas ---------- */

function emailAtual_() { return Session.getActiveUser().getEmail().toLowerCase(); }

/** A entrada de PESSOAS de quem está a usar o app, ou undefined. */
function eu_() {
  var eu = emailAtual_();
  return eu ? PESSOAS.filter(function (p) { return p.email.toLowerCase() === eu; })[0] : undefined;
}

function autorizado_() { return !!eu_(); }

function exigirAcesso_() { if (!autorizado_()) throw new Error('Esta conta Google não tem acesso.'); }

function prop_(nome) {
  var v = PropertiesService.getScriptProperties().getProperty(nome);
  if (!v) throw new Error('Falta executar a função configurar no editor.');
  return v;
}

function agenda_() {
  var a = CalendarApp.getCalendarById(prop_('AGENDA'));
  if (!a) throw new Error('A sua conta não vê a agenda ' + NOME_AGENDA + '.');
  return a;
}

function aba_(nome) { return SpreadsheetApp.openById(prop_(chavePlanilha_())).getSheetByName(nome); }

function agora_() { return Utilities.formatDate(new Date(), FUSO, 'yyyy-MM-dd HH:mm'); }

function data_(dia, hora) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(dia) || !/^\d{2}:\d{2}$/.test(hora)) throw new Error('Data ou hora inválida.');
  return Utilities.parseDate(dia + ' ' + hora, FUSO, 'yyyy-MM-dd HH:mm');
}

function dinheiro_(v, minimo) {
  if (typeof v !== 'number' || !isFinite(v) || v < minimo || v > 100000) throw new Error('Valor inválido.');
  return Math.round(v * 100) / 100;
}

function objeto_(texto) {
  var o = JSON.parse(texto);
  if (!o || typeof o !== 'object') throw new Error('Pedido inválido.');
  return o;
}

function texto_(v, maximo, nome) {
  if (typeof v !== 'string' || !v.trim() || v.length > maximo) throw new Error(nome + ' em falta ou inválido.');
  return v;
}

/** Valida um recebimento vindo da página. */
function recebimento_(r) {
  r.id = texto_(r.id, 100, 'Recebimento');
  data_(r.data, '00:00');
  if (FORMAS.indexOf(r.forma) < 0) throw new Error('Forma de pagamento inválida.');
  return { id: r.id, data: r.data, valor: dinheiro_(r.valor, 0.01), forma: r.forma, nota: String(r.nota || '').slice(0, 300) };
}

function naAgenda_(fn) {
  try { fn(); } catch (e) {
    throw new Error('O Google não deixou alterar a agenda. Confirme se a sua conta pode "Fazer alterações nos eventos" em ' + NOME_AGENDA + '. (' + e.message + ')');
  }
}

/** Acrescenta uma linha ao histórico; nada é apagado de lá. */
function registar_(acao, paciente, detalhe) {
  escrever_('Historico', aba_('Historico').getLastRow() + 1, { em: agora_(), por: emailAtual_(), acao: acao, paciente: paciente, detalhe: detalhe });
}

function comTrava_(fn) {
  var trava = LockService.getScriptLock();
  if (!trava.tryLock(15000)) throw new Error('O app está ocupado. Tente de novo.');
  try {
    var r = fn();
    SpreadsheetApp.flush();
    return r;
  } finally { trava.releaseLock(); }
}

function ler_(nome) {
  var cab = ABAS[nome];
  var aba = aba_(nome);
  var n = aba.getLastRow() - 1;
  if (n < 1) return [];
  return aba.getRange(2, 1, n, cab.length).getValues().map(function (linha) {
    var o = {};
    cab.forEach(function (c, i) {
      var v = linha[i];
      o[c] = v instanceof Date ? Utilities.formatDate(v, FUSO, 'yyyy-MM-dd') : v;
    });
    return o;
  });
}

function valores_() {
  return {
    consultas: ler_('Consultas').filter(function (c) { return c.chave; }),
    pagamentos: ler_('Pagamentos').filter(function (p) { return p.id && !p.anulado; }).map(function (p) {
      if (p.forma === 'Transferência') p.forma = 'Transferência IBAN'; // nome usado na primeira versão
      return p;
    }),
    contactos: ler_('Contactos').map(function (c) { return { chave: c.chave, telefone: String(c.telefone) }; }),
    mensagens: ler_('Mensagens'),
    modelo: (ler_('Config').filter(function (c) { return c.chave === 'mensagem'; })[0] || { texto: '' }).texto,
    historico: ler_('Historico').slice(-40).reverse(),
    planilha: SpreadsheetApp.openById(prop_(chavePlanilha_())).getUrl()
  };
}

/** Linha cuja primeira coluna é igual a `id`, ou -1. */
function linha_(nome, id) {
  var aba = aba_(nome);
  var n = aba.getLastRow() - 1;
  if (n < 1) return -1;
  var ids = aba.getRange(2, 1, n, 1).getValues();
  for (var i = 0; i < n; i++) if (String(ids[i][0]) === String(id)) return i + 2;
  return -1;
}

function gravar_(nome, obj) {
  var cab = ABAS[nome];
  var aba = aba_(nome);
  var n = linha_(nome, obj[cab[0]]);
  escrever_(nome, n < 0 ? aba.getLastRow() + 1 : n, obj);
}

function escrever_(nome, n, obj) {
  var cab = ABAS[nome];
  var aba = aba_(nome);
  if (n > aba.getMaxRows()) aba.insertRowsAfter(aba.getMaxRows(), 200);
  aba.getRange(n, 1, 1, cab.length).setValues([cab.map(function (c) {
    var v = obj[c];
    // O apóstrofo impede que um texto como "=..." vire fórmula.
    return typeof v === 'string' && /^[=+\-@]/.test(v) ? "'" + v : v;
  })]);
}
