'use strict';

let people = [];
const glyphs = {
  pin:'<path d="M20 10c0 5-8 11-8 11s-8-6-8-11a8 8 0 1 1 16 0Z"/><circle cx="12" cy="10" r="2.5"/>',
  back:'<path d="m15 5-7 7 7 7"/>',
  check:'<path d="m5 12 4 4L19 6"/>',
  shield:'<path d="M12 21s7-3.9 7-9V5l-7-3-7 3v7c0 5.1 7 9 7 9Z"/><path d="m9 11.5 2 2 4-4"/>',
  book:'<path d="M12 6c-2-2-5-2.5-9-1v13c4-1.5 7-1 9 1 2-2 5-2.5 9-1V5c-4-1.5-7-1-9 1Zm0 0v13"/>',
  heart:'<path d="M20.6 8.3c0 4.2-8.6 9.4-8.6 9.4S3.4 12.5 3.4 8.3A4.5 4.5 0 0 1 12 6.4a4.5 4.5 0 0 1 8.6 1.9Z"/>',
  mail:'<rect x="3" y="5" width="18" height="14" rx="3"/><path d="m4 7 8 6 8-6"/>',
  box:'<path d="m4 7 8-4 8 4v10l-8 4-8-4V7Zm0 0 8 4 8-4m-8 4v10"/>',
  bag:'<path d="M5 7h14l1 14H4L5 7Zm4 2V6a3 3 0 1 1 6 0v3"/>',
  wallet:'<rect x="3" y="6" width="18" height="13" rx="3"/><path d="M21 10h-5a2.5 2.5 0 0 0 0 5h5M5 6l9-4 2 4"/>',
  photo:'<rect x="3" y="5" width="18" height="14" rx="3"/><circle cx="9" cy="10" r="1"/><path d="m4 17 4-4 3 2 4-5 6 7"/>',
};
const media=Object.fromEntries(['hero','pack','uniform','stationery'].map(key=>[key,`/portal/assets/${key}.png`]));
const icon=name=>`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${glyphs[name]}</svg>`;
const ruNumber=new Intl.NumberFormat('ru-RU');
const money=value=>`${ruNumber.format(value)} ₽`;
const url=(page,id='')=>`#/${page}${id?`/${id}`:''}`;
const esc=value=>String(value??'').replace(/[&<>"']/g,char=>({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;' })[char]);
const button=(label,to,kind='primary')=>`<a class="button ${kind}" href="${to}">${esc(label)}</a>`;
const smallIcon=name=>`<span class="small-icon">${icon(name)}</span>`;
const designIcon=(name,size=18)=>`<img src="/portal/assets/${name}.svg" width="${size}" height="${size}" alt="">`;
const image=(art,label='')=>`<img src="${media[art]}" alt="${label}" width="760" height="760" decoding="async">`;
const main=document.querySelector('main');
const reducedMotion=window.matchMedia('(prefers-reduced-motion: reduce)');
const accountLink=document.querySelector('[data-account-link]');
let currentUser=null;

function showAccountLink(user) {
  currentUser=user;
  accountLink.href=url(user?'account':'login');
  accountLink.textContent=user?'Личный кабинет':'Войти';
}

async function api(route, method='GET', data) {
  const options={method};
  if(data instanceof FormData) options.body=data;
  else if(data!==undefined) {
    options.headers={'Content-Type':'application/json'};
    options.body=JSON.stringify(data);
  }
  let reply;
  try { reply=await fetch(`/api/${route}`,options); } catch { throw new Error('Сайт потерял связь с сервером. Повторите попытку.'); }
  let result;
  try { result=await reply.json(); } catch { throw new Error('Сервер не ответил. Повторите попытку.'); }
  if(!reply.ok) throw Object.assign(new Error(result.error||'Действие не удалось.'),{status:reply.status});
  return result;
}

function card(person,i) {
  return `<a class="card glass" data-art="${person.art}" href="${url('profile',person.id)}" style="--i:${i}">
    <div class="card-art"><span class="item-name">${esc(person.category)}</span>${image(person.art)}</div>
    <div class="card-body"><p>${esc([person.city, person.school].filter(Boolean).join(' · '))}</p><h3>${name(person)}</h3><span class="card-action">Открыть анкету <img src="/portal/assets/arrow.svg" width="18" height="18" alt=""></span></div></a>`;
}

function home() {
  return `<div class="home"><section class="hero" aria-labelledby="home-title">
    <div class="hero-copy" data-enter><h1 class="reveal" id="home-title">Помогите собрать <span>ребёнка к школе</span></h1>
      <p class="reveal two">Выберите школьника и подарите то, что нужно к урокам.</p>
      <div class="hero-actions reveal three">${button('Выбрать анкету',url('catalog'))}${button('Нужна помощь',url('family'),'secondary')}</div>
      <span class="region reveal three">${designIcon('pin')} Хабаровский край</span>
    </div>
    <div class="hero-art reveal two"><img class="figma-lens" src="/portal/assets/lens.svg" alt="" aria-hidden="true">
      <div class="hero-object">${image('hero','Фиолетовый стеклянный рюкзак, линейка и карандаш')}</div>
    </div></section>
    <section aria-labelledby="home-cases"><div class="section-head"><h2 id="home-cases">Кому нужна помощь</h2><a class="all-link" href="${url('catalog')}">Весь каталог</a></div>
      <div class="cards">${people.slice(0,3).map(card).join('')}</div>
    </section>
    <section class="steps glass" aria-labelledby="home-steps"><h2 id="home-steps">Как это работает</h2>
      <ol><li>${smallIcon('book')}Выберите вещь</li><li>${smallIcon('heart')}Помогите как удобно</li><li>${smallIcon('mail')}Получите отчёт</li></ol>
    </section><p class="privacy">${designIcon('shield')}В учебной версии используются вымышленные обезличенные анкеты.</p></div>`;
}

function wrap(title,content,opts={}) {
  const {back,backText='Назад',detail}=opts;
  return `<div class="view"><div class="view-head">${back?`<a class="back" href="${back}">${icon('back')}${esc(backText)}</a>`:''}<h1>${title}</h1>${detail?`<p>${esc(detail)}</p>`:''}</div>${content}</div>`;
}
const option=(value,label=value)=>`<option value="${esc(value)}">${esc(label)}</option>`;
function catalog() {
  const select=(key,label,options)=>`<div class="field"><label for="filter-${key}">${label}</label>
    <select class="select" id="filter-${key}" name="${key}">${options.map(value=>option(value)).join('')}</select></div>`;
  return wrap('Кому нужна помощь',`<form id="filters" class="filters glass" aria-label="Фильтры каталога">
    ${select('city','Город',['Все города',...new Set(people.map(p=>p.city))])}
    ${select('school','Школа',['Все школы',...new Set(people.map(p=>p.school).filter(Boolean))])}
    ${select('category','Категория',['Все категории',...new Set(people.map(p=>p.category))])}
    <button class="button secondary" type="reset">Сбросить</button></form>
    <output class="result-label" id="result" aria-live="polite"></output><div class="cards" id="cards"></div><p id="empty" class="glass empty" hidden>По этим фильтрам анкет нет.</p>`);
}
function filterCatalog(form) {
  const {city,category,school}=Object.fromEntries(new FormData(form));
  const found=people.filter(p=>(city==='Все города'||p.city===city)&&(category==='Все категории'||p.category===category)
    &&(school==='Все школы'||p.school===school));
  document.getElementById('cards').innerHTML=found.map(card).join('');
  document.getElementById('empty').hidden=found.length>0;
  document.getElementById('result').textContent=found.length===1?'Найдена 1 анкета':found.length?`Найдено ${found.length} анкеты`:'Анкеты не найдены';
}

const art=p=>`<aside class="side-art glass">${image(p.art)}</aside>`;
const summary=p=>`<aside class="panel glass"><span class="pill">${icon('heart')}Учебный сбор</span><h2>${esc(p.item)}</h2>
  <p>${money(p.raised)} из ${money(p.total)}</p><progress class="progress" aria-label="Собрано" max="${p.total}" value="${p.raised}"></progress><p>Осталось ${money(p.total-p.raised)}</p></aside>`;
const name=p=>`${esc(p.name)}, ${p.grade} класс`;
const back=(page,id)=>({back:url(page,id),backText:page==='catalog'?'К каталогу':page==='profile'?'К анкете':page==='methods'?'К способам помощи':page==='family'?'К разделу для семьи':page==='staff'?'К заявкам':'Назад'});
function profile(p) {
  return wrap(name(p),`<div class="split"><section class="panel glass"><span class="pill">${icon('shield')}Учебная анкета</span><h2>Что нужно к школе</h2>
    <div class="need"><div><strong>${esc(p.item)}</strong><p>${esc(p.need)}</p></div><span>${money(p.total)}</span></div>
    <div class="actions">${button('Помочь',url('methods',p.id))}</div></section>${art(p)}</div>`,{...back('catalog'),detail:[p.city,p.school].filter(Boolean).join(' · ')});
}
const methodsInfo={drop:['Передать вещь','Пункт сбора или посылка.','box'],market:['Купить онлайн','Поиск нужной вещи на маркетплейсе.','bag'],payment:['Внести по СБП','Любая сумма в пределах сбора.','wallet']};
function methods(p) {
  const cards=Object.entries(methodsInfo).map(([key,[title,desc,ico]])=>`<article class="method glass">${smallIcon(ico)}<h2>${title}</h2><p>${desc}</p>${button('Выбрать',url(key,p.id),'secondary')}</article>`).join('');
  return wrap('Как хотите помочь?',`<div class="methods">${cards}</div>`,{...back('profile',p.id),detail:`${p.name} · ${p.item}`});
}

const submit=label=>`<button class="button primary" type="submit">${label}</button>`;
function payment(p) {
  const limit=p.total-p.raised;
  if(limit===0) return wrap('Учебный сбор закрыт',summary(p),back('methods',p.id));
  const a=Math.min(500,limit), b=Math.min(1000,limit);
  const buttons=[...new Set([a,b])].filter(value=>value<limit).map(value=>`<button type="button" data-amount="${value}" aria-pressed="${value===a}">${money(value)}</button>`).join('');
  return wrap('Помочь через СБП',`<div class="split"><form class="panel glass" data-form="payment" data-person="${p.id}">
    <h2>Сумма взноса</h2><div class="amounts">${buttons}<button type="button" data-amount="${limit}" aria-pressed="${a===limit}">Весь остаток</button></div>
    <label class="field">Сумма, ₽<input name="amount" type="number" inputmode="numeric" required min="1" max="${limit}" value="${a}" step="1"></label>
    <p class="demo-small">Учебный взнос. Деньги не списываются.</p><div class="actions">${submit('Продолжить')}</div></form>${summary(p)}</div>`,back('methods',p.id));
}
function bank(p) {
  const payment=history.state?.payment;
  if(payment?.id!==p.id) return wrap('Сумма учебного взноса',button('Выбрать сумму',url('payment',p.id)),back('methods',p.id));
  return `<section class="checkout" aria-labelledby="checkout-title">
    <a class="back checkout-back" href="${url('payment',p.id)}">${icon('back')}Изменить сумму</a>
    <form class="checkout-form" data-form="bank" data-person="${p.id}">
      <div class="checkout-copy">
        <p class="checkout-label">Учебный взнос · ${money(payment.amount)}</p>
        <h1 id="checkout-title">Для<br class="checkout-break"> оплаты</h1>
        <p id="checkout-instructions">Нажмите на QR-код, чтобы подтвердить учебный взнос и открыть его статус.</p>
        <p class="checkout-note">При сканировании откроется GitHub.</p>
      </div>
      <input type="hidden" name="amount" value="${payment.amount}">
      <input type="hidden" name="request_id" value="${payment.requestId}">
      <div class="actions checkout-code">
        <button class="checkout-qr" type="submit" aria-label="Подтвердить учебный взнос и открыть статус" aria-describedby="checkout-instructions">
          <img src="/portal/assets/payment-qr.png" width="888" height="888" alt="">
        </button>
      </div>
    </form>
  </section>`;
}
function goods(p) {
  const options=['Принесу в пункт сбора','Отправлю посылкой'];
  return wrap('Передать вещь',`<div class="split"><form class="panel glass" data-form="drop" data-person="${p.id}">
      <h2>${esc(p.item)}</h2><label class="field">Способ передачи<select name="method" class="select">${options.map(i=>option(i)).join('')}</select></label>
      <p class="demo-small">Учебная заявка в пункт приёма.</p><div class="actions">${submit('Запланировать передачу')}</div></form>${art(p)}</div>`,back('methods',p.id));
}

const marketplaces={
  Ozon:{search:'https://www.ozon.ru/search/',query:'text'},
  Wildberries:{search:'https://www.wildberries.ru/catalog/0/search.aspx',query:'search'},
};
const marketplaceProducts={
  sasha:{
    Ozon:'https://www.ozon.ru/product/ryukzak-shkolnyy-dlya-malchika-1-klass-portfel-ortopedicheskiy-ranets-v-shkolu-s-brelokom-4116407285/',
    Wildberries:'https://www.wildberries.ru/catalog/74057378/detail.aspx',
  },
  lesha:{Ozon:'https://www.ozon.ru/product/mega-nabor-dlya-risovaniya-1960081328/'},
};
function marketplaceUrl(person,market) {
  const listing=marketplaceProducts[person.id]?.[market];
  if(listing) return listing;
  const platform=marketplaces[market];
  const search=new URL(platform.search);
  const query=person.item===person.need?person.item:`${person.item} ${person.need}`;
  search.searchParams.set(platform.query,query);
  return search.href;
}

function market(person) {
  const choices=Object.keys(marketplaces);
  return wrap('Купить онлайн',`<div class="split"><section class="panel glass" data-market-person="${person.id}">
      <h2>${esc(person.item)}</h2><p>${esc(person.need)}</p>
      <div class="field"><label for="marketplace">Маркетплейс</label><select class="select" id="marketplace">
        ${choices.map(choice=>option(choice)).join('')}</select></div>
      <div class="actions"><a class="button primary" href="${esc(marketplaceUrl(person,choices[0]))}" target="_blank"
        rel="noopener noreferrer" data-buy aria-describedby="marketplace-note">Купить ${designIcon('arrow')}</a></div>
      <p id="marketplace-note" class="demo-small">Маркетплейс откроется в новой вкладке.</p>
    </section>${art(person)}</div>`,back('methods',person.id));
}

function authForm(register=false,detail) {
  const title=register?'Регистрация':'Вход';
  const submitLabel=register?'Создать аккаунт':'Войти';
  return `<div class="auth-view">${wrap(title,`<form class="panel glass" data-form="${register?'register':'login'}">
    <label class="field">Логин<input name="login" autocomplete="username" minlength="3" maxlength="30" autocapitalize="none" spellcheck="false" required></label>
    ${register?'<p class="demo-small">От 3 до 30 символов. Подойдут буквы, цифры, точка, дефис и подчёркивание.</p>':''}
    <label class="field">Пароль<input name="password" type="password" autocomplete="${register?'new-password':'current-password'}" minlength="${register?10:1}" maxlength="128" required></label>
    ${register?`<p class="demo-small">От 10 символов.</p>
      <label class="field">Повторите пароль<input name="confirmation" type="password" autocomplete="new-password" minlength="10" maxlength="128" required></label>`:''}
    <div class="actions">${submit(submitLabel)}${button(register?'У меня есть аккаунт':'Зарегистрироваться',url(register?'login':'register'),'secondary')}</div>
  </form>`,{detail})}</div>`;
}

function account(data) {
  const activity=data.history.map(receipt=>`<li class="account-history-item">
    <div><h3>${esc(receipt.item)}</h3><p>${esc(data.stages[receipt.stage])}${receipt.kind==='bank'?` · ${money(receipt.amount)}`:''}</p></div>
    ${receipt.kind==='bank'?button('Статус оплаты',url('payment-status',receipt.code),'secondary'):button('Открыть отчёт',url('report',receipt.code),'secondary')}
  </li>`).join('');
  return wrap('Личный кабинет',`<div class="split"><section class="panel glass">
      <h2>История помощи</h2>${activity?`<ul class="account-history">${activity}</ul>`:'<p>Здесь появятся учебные взносы и передачи, оформленные после входа.</p>'}
      <div class="actions">${button('Выбрать анкету',url('catalog'))}</div></section>
    <form class="panel glass" data-form="logout"><div><p>Логин</p><h2 class="account-login">${esc(data.user.login)}</h2></div>
    <div class="actions"><button type="submit" class="button secondary">Выйти</button></div></form></div>`);
}

const receiptCode=/^[A-F0-9]{16}$/i;
const applicationCode=/^(?:DEMO-024|F-[A-F0-9]{10})$/i;
const codeLabel=code=>`<p class="notice">Код заявки <strong>${esc(code)}</strong></p>`;
function done(r) {
  if(r.kind==='bank') return paymentStatus(r);
  const p=people.find(person=>person.id===r.case_id);
  const title=r.kind==='market'?'Учебный заказ сохранён':'Передача запланирована';
  return wrap(title,`<div class="split"><section class="panel glass"><div class="success-icon">${icon('check')}</div>
    <h2>${esc(r.item)}</h2><p>${esc(r.method)}</p>${codeLabel(r.code)}<p>Сохраните код, чтобы отслеживать передачу.</p>
    <div class="actions">${button('Открыть отчёт',url('report',r.code))}${button('К каталогу',url('catalog'),'secondary')}</div>
    </section>${p?art(p):''}</div>`);
}
function paymentStatus(receipt) {
  return `<section class="checkout" aria-labelledby="status-title">
    <div class="checkout-status panel glass">
      <div class="success-icon">${icon('check')}</div>
      <h1 id="status-title">Статус оплаты</h1>
      <p class="checkout-result">Учебный взнос ${money(receipt.amount)} учтён</p>
      <p>${esc(receipt.item)}</p>
      ${codeLabel(receipt.code)}
      <div class="actions">${button('Открыть отчёт',url('report',receipt.code))}${button('К каталогу',url('catalog'),'secondary')}</div>
    </div>
  </section>`;
}
function report(r) {
  const lookup=`<form class="panel glass" data-form="lookup"><label class="field">Код заявки
    <input name="code" maxlength="16" minlength="16" autocomplete="off" required value="${esc(r?.code)}"></label>
    <div class="actions">${submit('Найти отчёт')}</div></form>`;
  if(!r) return wrap('Отчёт о помощи',lookup,{detail:'Введите код, полученный при оформлении заявки.'});
  const stages=r.stages.map((label,i)=>`<li class="${i>r.stage?'pending':''}" ${i===r.stage?'aria-current="step"':''}>
    ${smallIcon(i<=r.stage?'check':'box')}<span><span>${esc(label)}</span><small>${i===r.stage?'Текущий этап':i>r.stage?'Ожидается':'Выполнено'}</small></span></li>`).join('');
  return wrap('Отчёт о помощи',`<div class="split"><section class="panel glass"><h2>${esc(r.item)}</h2>
    ${codeLabel(r.code)}<ol class="timeline">${stages}</ol></section>${lookup}</div>`);
}
function family() {
  return wrap('Помощь к школе',`<div class="split"><section class="panel glass"><h2>Как получить помощь</h2><ol class="timeline">
    <li>${smallIcon('mail')}Заполните учебную заявку</li><li>${smallIcon('book')}Укажите, что нужно к школе</li><li>${smallIcon('box')}Сохраните код заявки</li></ol>
    <div class="actions">${button('Подать заявку',url('application'))}</div></section>
    <section class="panel glass">${smallIcon('photo')}<h2>Уже получили вещи?</h2><div class="actions">${button('Загрузить фотоотчёт',url('upload'),'secondary')}</div></section></div>`);
}
function application() {
  return wrap('Заявка на помощь',`<form data-form="family" class="panel glass">
    <p class="demo-small">Для учебной заявки используйте вымышленное имя и описание вещи.</p>
    <label class="field">Условное имя<input name="name" maxlength="32" autocomplete="off" placeholder="Например, Ребёнок А." required></label>
    <label class="field">Класс<input name="grade" type="number" min="1" max="11" step="1" inputmode="numeric" required></label>
    <label class="field">Город<select class="select" name="city">${['Комсомольск-на-Амуре','Хабаровск'].map(i=>option(i)).join('')}</select></label>
    <label class="field">Категория<select class="select" name="category">${['Рюкзак','Форма','Канцелярия'].map(i=>option(i)).join('')}</select></label>
    <label class="field">Что нужно<input name="item" maxlength="80" autocomplete="off" required></label>
    <div class="actions">${submit('Отправить заявку')}</div></form>`,back('family'));
}
function applicationDone(code) {
  return wrap('Заявка принята',`<section class="panel glass"><div class="success-icon">${icon('check')}</div>
    <p>Заявка поступила в учебный кабинет соцзащиты.</p>${codeLabel(code)}<div class="actions">${button('На главную',url(''))}</div></section>`);
}
function upload() {
  return wrap('Фотоотчёт семьи',`<form data-form="upload" class="panel glass">
    <label class="field">Код передачи<input name="code" maxlength="16" minlength="16" autocomplete="off" required></label>
    <label class="field">Фото полученной вещи<input name="photo" type="file" accept="image/png,image/jpeg,image/webp,.png,.jpg,.jpeg,.webp" required></label>
    <p class="demo-small">Подойдёт фото вещи без лиц и документов. Формат JPG, PNG или WebP, до 4 МБ. Фото сохраняется в локальной базе.</p>
    <div class="actions">${submit('Сохранить фотоотчёт')}</div></form>`,back('family'));
}
function uploadDone(receipt) {
  return wrap('Получение подтверждено',`<section class="panel glass"><div class="success-icon">${icon('check')}</div>
    <p>Фотоотчёт сохранён. Статус передачи обновлён.</p><div class="actions">${button('Открыть отчёт',url('report',receipt))}</div></section>`);
}
function staff({applications}) {
  return wrap('Заявки семей',`<div class="stack"><div class="actions">${button('Передача вещей',url('handling'),'secondary')}</div>
    ${applications.map(item=>`<article class="panel glass"><span class="pill">${item.published_id?'Опубликована':'Ожидает проверки'}</span>
      <h2>${esc(item.item)}</h2><p>${name(item)} · ${esc(item.code)}</p><div class="actions">
      ${item.published_id?button('Открыть анкету',url('profile',item.published_id),'secondary'):button('Проверить анкету',url('publish',item.code))}
    </div></article>`).join('')||'<p class="panel glass">Пока заявок нет.</p>'}</div>`,{detail:'Учебный кабинет соцзащиты'});
}
function publish(item) {
  if(!item) throw new Error('Заявка не найдена.');
  if(item.published_id) return wrap('Анкета опубликована',button('Открыть анкету',url('profile',item.published_id)),back('staff'));
  return wrap('Публикация анкеты',`<form class="panel glass" data-form="publish" data-code="${item.code}">
    <h2>${esc(item.item)}</h2><p>${name(item)} · ${esc(item.city)} · ${esc(item.category)}</p>
    <label class="field">Стоимость вещи, ₽<input name="total" type="number" min="1" max="100000" step="1" inputmode="numeric" required></label>
    <div class="actions">${submit('Опубликовать в каталоге')}</div></form>`,back('staff'));
}
function handling({deliveries,stages}) {
  return wrap('Передача вещей',`<div class="stack">${deliveries.map(item=>`
    <form class="panel glass" data-form="advance" data-code="${item.code}" data-stage="${item.stage+1}">
      <span class="pill">${esc(stages[item.stage])}</span><h2>${esc(item.item)}</h2>${codeLabel(item.code)}
      ${item.has_photo?'<p>Фотоотчёт получен.</p>':''}<div class="actions">${item.stage<3?submit(stages[item.stage+1]):''}
      ${button('Открыть отчёт',url('report',item.code),'secondary')}</div>
    </form>`).join('')||'<p class="panel glass">Пока передач нет.</p>'}</div>`,back('staff'));
}

const pages={home,catalog,profile,methods,payment,bank,drop:goods,market,family,application,upload};
const personPages=new Set(['profile','methods','payment','bank','drop','market']);
const familyPages=new Set(['family','application','application-done','upload','upload-done']);
const accountPages=new Set(['login','register','account']);

async function route(page,id) {
  if(page==='account'||(currentUser&&accountPages.has(page))) {
    try {
      const data=await api('account');
      showAccountLink(data.user);
      return account(data);
    } catch(error) {
      if(error.status!==401) throw error;
      showAccountLink(null);
      return authForm(false,'Войдите, чтобы открыть личный кабинет.');
    }
  }
  if(page==='login'||page==='register') return authForm(page==='register');
  if(personPages.has(page)) {
    const person=people.find(p=>p.id===id);
    if(!person) throw new Error('Анкета не найдена.');
    return pages[page](person);
  }
  if(Object.hasOwn(pages,page)) return pages[page]();
  if(page==='report'&&!id) return report();
  if(['done','payment-status','report','upload-done'].includes(page)) {
    if(!receiptCode.test(id||'')) throw new Error('Проверьте код заявки.');
    const data=await api(`reports/${id}`);
    if(page==='done') return done(data);
    if(page==='payment-status') {
      if(data.kind!=='bank') throw new Error('Для этой заявки нет учебного взноса.');
      return paymentStatus(data);
    }
    if(page==='upload-done'&&data.has_photo) return uploadDone(data.code);
    return report(data);
  }
  if(page==='application-done'&&applicationCode.test(id||'')) {
    return applicationDone((await api(`family/${id}`)).code);
  }
  if(['staff','publish','handling'].includes(page)) {
    const data=await api('staff');
    if(page==='publish') return publish(data.applications.find(item=>item.code===id));
    return page==='staff'?staff(data):handling(data);
  }
  return home();
}
let renderVersion=0;
let refreshCatalog=true;
const initialAccount=api('auth/session').then(({user})=>showAccountLink(user),()=>null);
async function render(moveFocus=false) {
  const version=++renderVersion;
  const [page='home',id]=location.hash.replace(/^#\/?/,'').split('/');
  let content;
  main.setAttribute('aria-busy','true');
  try {
    if(refreshCatalog) {
      [people]=await Promise.all([api('cases'),initialAccount]);
      refreshCatalog=false;
    }
    content=await route(page,id);
  } catch(error) {
    const fallback=['report','done','payment-status'].includes(page)?'report':'catalog';
    content=wrap('Не удалось открыть страницу',`<section class="panel glass"><p role="alert">${esc(error.message)}</p>
      <div class="actions">${button(fallback==='report'?'Ввести код':'К каталогу',url(fallback))}
      <button class="button secondary" type="button" data-retry>Повторить</button></div></section>`);
  }
  if(version!==renderVersion) return;
  main.innerHTML=content;
  document.body.classList.toggle('checkout-active',Boolean(main.querySelector('.checkout')));
  main.removeAttribute('aria-busy');
  const nav=familyPages.has(page)?'family':accountPages.has(page)?'account':page;
  for(const a of document.querySelectorAll('[data-nav]')) {
    if(a.dataset.nav===nav)a.setAttribute('aria-current','page');
    else a.removeAttribute('aria-current');
  }
  const filters=document.getElementById('filters');
  if(filters)filterCatalog(filters);
  if(moveFocus){
    window.scrollTo({top:0,behavior:'instant'});
    main.focus({preventScroll:true});
  }
}

main.addEventListener('click',event=>{
  if(event.target.closest('[data-retry]')) {
    refreshCatalog=true;
    render();
  }
  const amount=event.target.closest('[data-amount]');
  if(amount){
    const form=amount.closest('form');
    form.elements.amount.value=amount.dataset.amount;
    for(const button of form.querySelectorAll('[data-amount]'))button.setAttribute('aria-pressed',String(button===amount));
  }
});
main.addEventListener('change',event=>{
  if(event.target.form?.id==='filters')filterCatalog(event.target.form);
  if(event.target.id==='marketplace') {
    const section=event.target.closest('[data-market-person]');
    const person=people.find(item=>item.id===section.dataset.marketPerson);
    section.querySelector('[data-buy]').href=marketplaceUrl(person,event.target.value);
  }
});
main.addEventListener('reset',event=>{
  if(event.target.id==='filters')requestAnimationFrame(()=>filterCatalog(event.target));
});
main.addEventListener('input',event=>{
  if(event.target.name==='amount')for(const button of event.target.form.querySelectorAll('[data-amount]'))button.setAttribute('aria-pressed',String(button.dataset.amount===event.target.value));
});
main.addEventListener('submit',async event=>{
  event.preventDefault();
  const form=event.target;
  const type=form.dataset.form;
  const control=form.querySelector('button[type="submit"]');
  if(!control||control.disabled) return;
  const data=new FormData(form);
  const fields=Object.fromEntries(data);
  const caseId=form.dataset.person;
  const startHash=location.hash;
  const previousError=form.querySelector('[role="alert"]');
  previousError?.remove();
  control.disabled=true;
  try {
    let target;
    if(['register','login','logout'].includes(type)) {
      if(type==='register'&&fields.password!==fields.confirmation) throw new Error('Введённые пароли не совпадают.');
      const {user}=await api(`auth/${type}`,'POST',type==='logout'?{}:{login:fields.login,password:fields.password});
      showAccountLink(user);
      target=url(user?'account':'login');
    } else if(type==='payment') {
      history.pushState({payment:{id:caseId,amount:Number(fields.amount),requestId:crypto.randomUUID()}},'',url('bank',caseId));
      render(true);
      return;
    } else if(['bank','drop'].includes(type)) {
      if(!fields.request_id) {
        const signature=JSON.stringify(fields);
        if(form.dataset.signature!==signature) {
          form.dataset.signature=signature;
          form.dataset.requestId=crypto.randomUUID();
        }
      }
      const result=await api('contributions','POST',{
        kind:type,case_id:caseId,request_id:fields.request_id||form.dataset.requestId,amount:Number(fields.amount),method:fields.method,
      });
      refreshCatalog=true;
      target=url(type==='bank'?'payment-status':'done',result.receipt);
    } else if(type==='lookup') {
      const code=fields.code.trim().toUpperCase();
      if(!receiptCode.test(code)) throw new Error('Введите 16 символов кода из подтверждения заявки.');
      await api(`reports/${code}`);
      target=url('report',code);
    } else if(type==='family') {
      const result=await api('family','POST',{...fields,grade:Number(fields.grade)});
      target=url('application-done',result.code);
    } else if(type==='upload') {
      const result=await api('photo-report','POST',data);
      target=url('upload-done',result.receipt);
    } else if(type==='publish') {
      await api(`staff/publish/${form.dataset.code}`,'POST',{total:Number(fields.total)});
      refreshCatalog=true;
      target=url('staff');
    } else if(type==='advance') {
      await api(`staff/advance/${form.dataset.code}`,'POST',{stage:Number(form.dataset.stage)});
      target=url('handling');
    }
    if(!target||location.hash!==startHash) return;
    if(target===startHash) render();
    else location.hash=target;
  } catch(error) {
    const feedback=document.createElement('p');
    feedback.className='error';
    feedback.setAttribute('role','alert');
    feedback.textContent=error.message;
    control.closest('.actions').before(feedback);
  } finally {
    control.disabled=false;
  }
});
main.addEventListener('pointermove',event=>{
  if(event.pointerType!=='mouse'||reducedMotion.matches)return;
  const area=event.target.closest('.hero-art,.card');
  if(!area)return;
  const bounds=area.getBoundingClientRect();
  const x=(event.clientX-bounds.left)/bounds.width;
  const y=(event.clientY-bounds.top)/bounds.height;
  if(area.classList.contains('hero-art')){
    area.style.setProperty('--x',`${(x-.5)*22}px`);
    area.style.setProperty('--y',`${(y-.5)*20}px`);
  }else{
    area.style.setProperty('--shine-x',`${x*100}%`);
    area.style.setProperty('--shine-y',`${y*100}%`);
  }
});
main.addEventListener('pointerout',event=>{
  const area=event.target.closest('.hero-art');
  if(area&&!area.contains(event.relatedTarget)){
    area.style.removeProperty('--x');area.style.removeProperty('--y');
  }
});
document.querySelector('.skip').addEventListener('click',event=>{event.preventDefault();main.focus();});
window.addEventListener('hashchange',()=>render(true));
render();
