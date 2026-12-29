/* Accessible month calendar with closed days disabled. Server remains authoritative. */
(() => {
  const input = document.getElementById('pickupDate');
  const form = document.getElementById('customerForm');
  if (!input || !form) return;
  const panel = document.createElement('div');
  panel.style.cssText = 'margin:8px 0;display:grid;gap:8px;max-width:380px';
  const notice = document.createElement('div');
  notice.setAttribute('role','status');
  notice.style.cssText = 'font-size:.9rem;line-height:1.4';
  const nav = document.createElement('div');
  nav.style.cssText = 'display:flex;align-items:center;justify-content:space-between;gap:8px';
  const title = document.createElement('strong');
  const grid = document.createElement('div');
  grid.style.cssText = 'display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;text-align:center';
  const button = (label, fn) => {
    const b = document.createElement('button'); b.type='button'; b.textContent=label;
    b.style.cssText='font:inherit;border:1px solid #c9c9c9;border-radius:6px;padding:7px 2px;background:#fff;color:#222;cursor:pointer;min-width:0';
    if(fn) b.addEventListener('click',fn);
    return b;
  };
  const dateKey = d => [d.getFullYear(),String(d.getMonth()+1).padStart(2,'0'),String(d.getDate()).padStart(2,'0')].join('-');
  const today = () => new Intl.DateTimeFormat('sv-SE',{timeZone:'Europe/Paris',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  let month = new Date((input.value || today())+'T12:00:00'); month.setDate(1);
  let rows = null;
  let loadError = false;
  const closed = key => rows && rows.find(x => x.start <= key && key <= x.end);
  const eligible = key => key > today() && [2,4,6].includes(new Date(key+'T12:00:00').getDay()) && !closed(key);
  const shift = delta => {month.setMonth(month.getMonth()+delta); render();};
  const prev = button('‹',()=>shift(-1));prev.setAttribute('aria-label','Mois précédent');
  const next = button('›',()=>shift(1));next.setAttribute('aria-label','Mois suivant');
  nav.append(prev,title,next);
  panel.append(nav,grid,notice);
  input.insertAdjacentElement('afterend',panel);
  // Keep the original field and listeners so the order flow remains unchanged.
  input.readOnly = true;
  input.setAttribute('aria-label','Date de retrait sélectionnée');
  function render(){
    title.textContent=month.toLocaleDateString('fr-FR',{month:'long',year:'numeric'});
    grid.replaceChildren();
    ['L','M','M','J','V','S','D'].forEach(x=>{const el=document.createElement('span');el.textContent=x;grid.append(el);});
    const offset=(month.getDay()+6)%7;
    for(let i=0;i<offset;i++) grid.append(document.createElement('span'));
    const count=new Date(month.getFullYear(),month.getMonth()+1,0).getDate();
    let monthClosed=false;
    for(let day=1;day<=count;day++){
      const key=dateKey(new Date(month.getFullYear(),month.getMonth(),day,12));
      const closure=closed(key);
      if(closure && key>today()) monthClosed=true;
      const b=button(String(day),()=>{
        input.value=key;input.dispatchEvent(new Event('change',{bubbles:true}));render();
      });
      b.disabled=!rows || !eligible(key);
      if(b.disabled){b.style.background=closure?'#eee0e0':'#f1f1f1';b.style.color='#777';b.style.cursor='not-allowed';}
      if(closure){b.title=closure.reason || 'Fermeture exceptionnelle';b.setAttribute('aria-label',key+' — fermé');b.style.textDecoration='line-through';}
      else b.setAttribute('aria-label',key);
      if(input.value===key && !b.disabled){b.style.background='#6d2535';b.style.color='#fff';b.setAttribute('aria-pressed','true');}
      grid.append(b);
    }
    prev.disabled=dateKey(month).slice(0,7)<=today().slice(0,7);
    notice.textContent=loadError?'Impossible de vérifier les disponibilités. Actualisez la page pour réessayer.':!rows?'Chargement des disponibilités…':monthClosed?'Dates barrées : fermeture exceptionnelle. Choisissez un autre jour de marché.':'Choisissez un mardi, jeudi ou samedi disponible.';
  }
  form.addEventListener('submit',e=>{
    if(!rows || !input.value || !eligible(input.value)){
      e.preventDefault();e.stopImmediatePropagation();
      notice.textContent='Choisissez une date de retrait disponible.';
      title.scrollIntoView({block:'nearest'});
      next.focus();
    }
  },true);
  render();
  fetch('/api/closures',{cache:'no-store'}).then(r=>{if(!r.ok)throw Error();return r.json();}).then(data=>{
    if(!Array.isArray(data.periods))throw Error();
    rows=data.periods;
    if(input.value && !eligible(input.value)){input.value='';input.dispatchEvent(new Event('change',{bubbles:true}));}
    render();
  }).catch(()=>{loadError=true;render();});
})();
