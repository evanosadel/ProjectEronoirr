/* SFX OYUN BAĞLANTISI — hangi oyun olayı hangi sesi çalar. kaynak/oyun/700-ses-sistemi.js yalnızca SFXGame(api) çağırır. */
(function(){
'use strict';
/* ---------- MERKEZİ EŞLEME ---------- */
/* oyunun eski ses adları -> yeni kitaplık; null: bu olayı aşağıdaki bağlantı zaten daha doğru sesle çalıyor */
const ALIAS={click:'ui_click',select:'ui_select',open:'ui_open',drink:null,swing:'miss',swing_1:'miss',swing_2:'miss',swing_3:'miss',hit:'mat_flesh',hit_1:'mat_metal',hit_2:'mat_stone',hit_3:'mat_flesh',
 voice:null,voice_1:'effort',voice_2:'effort',voice_3:'effort',voice_4:'effort',voicecast:null,hurt:null,kill:null,death:null,monster_death:null,undead_groan:null,
 ult:'magic_burst',fire:'fire_breath',bolt:'tower_shot',ice:'magic_burst',earth:'boom',dark:'magic_burst',wind:'dodge',storm:'magic_burst',void:'magic_burst',holy:'rune',nature:'rune',blood:'mat_flesh',beast:'cr_beast_atk',
 vn_1:'mv_cloth',vn_2:'mv_leather',vn_3:'mv_cloth'};
/* hasar/ölüm zinciri içinde çalınırsa yok sayılan eski çağrılar (çift tetiklemeyi önler) */
const INNER=new Set(['hit','hurt','kill','death','boom','roar','monster_death','stone_break','hit_1','hit_2','hit_3','vb_3']);
const HERO={kahin:{w:.7,gear:'cloth'},ruzgar:{w:1.16,gear:'leather'},simsek:{w:1.03,gear:'armor'},kor:{w:.9,gear:'cloth'},buz:{w:1.2,gear:'cloth'},dag:{w:.68,gear:'armor',heavy:1},gelen:{w:.95,gear:'cloth'},zumrut:{w:.8,gear:'leather',heavy:1},berserk:{w:.74,gear:'armor',heavy:1},forsaken:{w:.88,gear:'cloth'}};
/* aynı kökten gelen kahraman kimlikleri için bankalar */
const BANK=id=>HERO[id]?id:null;
const FAM=[[/golem|dag|giant/,'golem'],[/treant|thorn/,'treant'],[/skeleton|iskelet|kemik/,'undead'],[/zombie|priest|ghoul/,'undead'],[/wolf|kurt|spider|orumcek|beast/,'beast'],[/dragon|ejder|drake|whelp/,'drake'],[/imp|demon|iblis|creep/,'fiend'],[/knight|ninja|haydut|bandit|minion|archer|hayalet/,'human']];
/* yeteneğin patlama anı (sn, yetenek bırakıldıktan sonra); sk_<id>_i sesi çalınır */
const HITS={gravity:()=>[1.4],storm:()=>[.55,.73,.91],swords:()=>[.82],area:k=>[k.delay||0],beam:k=>[k.charge||0]};
const HITS_ID={zum3:()=>[.73],bz10:()=>[1],pusu:(k,d)=>[Math.min(k.range||d,d)/26+.03]};
const AT_TARGET=/^(area|zone|gravity|dome|cage|wall|swords|storm|curse)$/;
const SURF={grass:'grass',sand:'sand',ice:'ice',sky:'ice',wood:'wood'};
const ROOMS={hub:'open',moba:'open',cracked:'hall',ring:'stone',cobble:'stone',tiles:'hall',grass:'open',ice:'ice',sand:'open',sky:'open'};
const AMB={hub:[['wind',.5],['wood',.35],['fire',.3]],moba:[['forest',.55],['wolves',.4]],cracked:[['fire',.5],['thunder',.4]],ring:[['thunder',.55],['wolves',.35]],cobble:[['drip',.6],['wind',.3]],tiles:[['wind',.45],['wood',.3]],grass:[['forest',.6]],ice:[['wind',.7]],sand:[['swamp',.55]],sky:[['wind',.6],['thunder',.35]]};
const now=()=>performance.now();

window.SFXGame=function(api){
 const S=window.SFX,H={};let ctx=null,shotCtx=null,inHurt=0,inShots=0,uiAt=0,detAt=0;const gate={};
 const once=(k,ms)=>{const t=now();if(t-(gate[k]||-1e9)<ms)return false;gate[k]=t;return true;};
 const mineOf=u=>!!u&&(u.isMe||(u.owner&&u.owner.isMe));
 const famOf=t=>{const n=((t.model&&t.model.rig&&t.model.rig.name)||'')+' '+(t.look||'')+' '+t.kind;for(const [r,f] of FAM)if(r.test(n))return f;return'fiend';};
 const matOf=t=>{const n=(t.model&&t.model.rig&&t.model.rig.name)||'';return /golem/.test(n)||t.kind==='tower'||t.kind==='ancient'?'stone':/treant|thorn/.test(n)?'wood':/skeleton/.test(n)?'bone':/priest|hayalet/.test(n)?'soul':/knight|minion/.test(n)||(t.def&&HERO[t.def.id]&&HERO[t.def.id].gear==='armor')?'metal':'flesh';};
 /* dinleyici konumu; ışınlanma ve doğuşta 70 ms'lik takibi beklemesin diye oyuncunun kendi sesinden önce de tazelenir */
 const hear=()=>{const g=api.state(),me=api.me(),pl=api.pl();if(g==='hub'&&pl){const y=api.yaw();S.listen(pl.g.position.x,pl.g.position.z,Math.sin(y),Math.cos(y));}else if(me){/* kamera sabit: sağ/sol ekrana göre */const v=api.view();S.listen(me.x,me.z,v[0],v[1]);}};
 const P=(n,o)=>{if(o&&o.mine)hear();return S.play(n,o);};
 /* ---------- eski çağrı noktaları ---------- */
 H.play=(n,vol,pos)=>{if(!n)return;if((inHurt||ctx)&&INNER.has(n)||ctx&&!/^(level|buy|deny)$/.test(n))return;
  if(n==='boom'&&(inShots&&shotCtx||now()-detAt<260))return;
  let m=n in ALIAS?ALIAS[n]:n;if(!m)return;if(!S.has(m)){if(once('yok'+m,1e9))console.warn('SFX: tanımsız ses adı:',m);return;}const c=S.CLASS[window.SFX_MANIFEST[m][0]];if(c.bus==='ui')uiAt=now();
  P(m,pos&&!pos.isMe?{x:X(pos),z:Z(pos)}:{mine:true,flat:1});};
 const X=p=>p.x!=null?p.x:p.g?p.g.position.x:0,Z=p=>p.z!=null?p.z:p.g?p.g.position.z:0;
 H.playFile=(n,o)=>{o=o||{};if(ctx||inHurt&&INNER.has(n))return null;let m=n in ALIAS?ALIAS[n]:n;if(n==='deny'&&o.pan!=null)m='interrupt';if(!m||!S.has(m))return null;
  return P(m,{flat:1,vol:Math.min(1.1,(o.vol==null?.6:o.vol)*1.5),pan:o.pan||0,rate:o.rate});};
 H.step=(u,x,z,floor,quiet)=>{const id=u.def?u.def.id:u.id,h=HERO[id]||{w:1},k=u.isMe?'me':(u.netId||(u.def&&u.def.id+u.team)||'o');if(!once('st'+k,170))return;const o={x,z,mine:u.isMe,who:u,vol:quiet?.6:1,rate:.86+h.w*.14};
  P('fs_'+floor,o);if(h.heavy)P('fs_heavy',o);if(h.gear&&Math.random()<.4)P('mv_'+h.gear,o);};
 H.surface=f=>SURF[f]||'stone';
 H.effort=u=>{if(u.isMe||Math.random()<.4)P('effort',{x:u.x,z:u.z,mine:u.isMe,who:u,rate:.8+.2*((HERO[u.def&&u.def.id]||{w:1}).w)});};
 H.tell=b=>P('boss_tell',{x:b.x,z:b.z});
 H.ev=(n,u)=>{if(n==='miss')P('miss',{x:u.x,z:u.z,mine:u.isMe,who:u});else if(n==='crit')H._crit=1;else P(n,u?{x:u.x,z:u.z,mine:u.isMe}:{flat:1});};
 /* zamanlayıcıya giren iş, onu başlatan yeteneğin kimliğini taşır */
 H.bind=fn=>{const c=ctx;return c?()=>{const p=ctx;ctx=c;try{fn();}finally{ctx=p;}}:fn;};

 /* ---------- yetenekler ---------- */
 const free=fn=>{const p=ctx;ctx=null;try{return fn();}finally{ctx=p;}};
 H.wrapCast=f=>function(u,i,tx,tz){const k=api.skillAt(u,i),id=api.skillIdAt(u,i),was=u.casting,ox=u.x,oz=u.z,p=ctx;ctx={skill:id,u};let ok;try{ok=f(u,i,tx,tz);}finally{ctx=p;}
  if(!ok||!k)return ok;
  u._ct=now();
  if(u.casting&&u.casting!==was){const c=u.casting,h=u.def&&u.def.id;if(HERO[h]&&(u.isMe||c.ct>=.3))u._sv={c,v:P('cast_'+h+'_'+(c.ct>=.6?'uzun':c.ct>=.3?'orta':'kisa'),{ref:u,who:u,mine:u.isMe,rate:Math.max(.8,Math.min(1.25,(c.ct>=.6?.72:c.ct>=.3?.42:.2)/c.ct))})};return ok;}
  if(u._sv){u._sv.v&&u._sv.v.stop(.05);u._sv=null;}
  release(u,k,id,ox,oz,tx,tz);return ok;};
 function release(u,k,id,ox,oz,tx,tz){let dx=tx-ox,dz=tz-oz,d=Math.hypot(dx,dz)||1;const r=Math.min(d,k.range||d),px=ox+dx/d*r,pz=oz+dz/d*r,at=AT_TARGET.test(k.kind),n='sk_'+id,who={who:u,mine:u.isMe};
  if(S.has(n))P(n,at?Object.assign({x:px,z:pz},who):Object.assign({ref:k.kind==='blink'?{x:u.x,z:u.z}:u},who));
  if(!S.has(n+'_i')||k.explode||k.kind==='bolt')return;
  const T=(HITS_ID[id]||HITS[k.kind]||(()=>[]))(k,d),L=k.range||10;
  for(const t of T)free(()=>api.after(t,()=>{if(!u.alive&&!at)return;if(k.kind==='beam'&&u.stun>0)return;detAt=now();P(n+'_i',at?Object.assign({x:px,z:pz},who):Object.assign({x:u.x+(k.kind==='beam'?dx/d*Math.min(3,L*.2):0),z:u.z+(k.kind==='beam'?dz/d*Math.min(3,L*.2):0)},who));}));}
 /* ---------- mermiler ---------- */
 H.wrapAddShot=f=>function(o){const s=f(o);if(s&&ctx){s._sc=ctx;const a=s.hit.add.bind(s.hit);s.hit.add=e=>{shotCtx=s._sc;return a(e);};}return s;};
 H.wrapUpdateShots=f=>function(dt){const b=api.shots();inShots=1;shotCtx=null;let tag=null;for(const s of b)if(s._sc&&s._sc.skill&&S.has('sk_'+s._sc.skill+'_i')){(tag=tag||[]).push(s);shotCtx=s._sc;}
  try{return f(dt);}finally{inShots=0;shotCtx=null;if(tag){const live=new Set(api.shots());for(const s of tag)if(!live.has(s)){detAt=now();P('sk_'+s._sc.skill+'_i',{x:s.x,z:s.z,who:s._sc.u,mine:mineOf(s._sc.u)});}}}};
 /* ---------- temel saldırı ---------- */
 H.wrapBasic=f=>function(u,t){const h=u.kind==='hero'?u.def.id:u.clone?u.clone.def.id:null,o={x:u.x,z:u.z,who:u,mine:u.isMe};
  if(HERO[h])P('atk_'+h,o);else P('cr_'+famOf(u)+'_atk',o);if(u.kind==='hero'&&Math.random()<.3)H.effort(u);
  const p=ctx;ctx={basic:h,u};try{return f(u,t);}finally{ctx=p;}};
 /* ---------- hasar ve ölüm ---------- */
 H.wrapHurt=f=>function(t,a,src,o){const tick=o&&o.tick,sh=t.shield||0,al=t.alive,c=ctx||shotCtx;H._crit=0;inHurt++;let r;try{r=f.apply(this,arguments);}finally{inHurt--;}
  if(!al||tick)return r;const ow=src&&(src.owner||src),mine=mineOf(ow)||t.isMe,q={x:t.x,z:t.z,mine,who:ow&&ow.kind==='hero'?ow:null};
  if(sh>0&&!(t.shield>0)&&t.alive)P('shield_break',{x:t.x,z:t.z,mine:t.isMe||mine});else if(sh>0&&!(r>0)){P('shield_hit',q);return r;}
  if(!(r>0))return r;const basic=c&&'basic'in c,h=basic?c.basic:ow&&ow.def&&ow.def.id;
  if(basic&&HERO[h])P('bhit_'+h,q);
  if(basic||now()-detAt>120)P('mat_'+matOf(t),Object.assign({},q,{vol:basic?.75:.9}));
  if(!basic&&HERO[h]&&c&&c.skill&&!S.has('sk_'+c.skill+'_i'))P('bhit_'+h,q);
  if(H._crit){P('crit',q);}
  if(t.isMe)P('hurt_me',{flat:1,mine:true,vol:Math.min(1.1,.6+r/Math.max(1,t.maxHp)*4)});return r;};
 H.wrapDie=f=>function(t,k){const was=t.alive!==false;inHurt++;let r;try{r=f.apply(this,arguments);}finally{inHurt--;}if(!was)return r;const o={x:t.x,z:t.z,mine:mineOf(k)};
  if(t.kind==='hero'){if(t.isMe)P('death_me',{flat:1});else P('death_hero',o);if(k&&k.isMe&&k!==t)P('kill_confirm',{flat:1,delay:.08});}
  else if(t.kind==='tower'||t.kind==='ancient'||t.kind==='guard')P('tower_fall',o);
  else if(/boss/.test(t.kind)||t.bid)P('boss_death',{x:t.x,z:t.z});
  else if(t.kind!=='clone')P('cr_'+famOf(t)+'_die',o);return r;};
 H.wrapDrink=f=>function(u,ty){const p=ctx;ctx={drink:1};let ok;try{ok=f(u,ty);}finally{ctx=p;}if(ok)P(ty==='hp'?'drink_hp':'drink_mp',{x:u.x,z:u.z,mine:u.isMe});return ok;};
 /* ---------- durum takibi: 70 ms ---------- */
 const st={cd:[],hp:0,alive:new WeakMap(),beat:0,dash:new WeakMap(),load:0};
 /* kahramanın kendi bankası + kuşandığı (dükkândan ya da başka kahramandan gelen) yeteneklerin bankaları */
 const load=h=>{if(h.def&&BANK(h.def.id))S.need(h.def.id);for(const L of[h.skills,h.specials])if(L)for(const id of L){const m=window.SFX_MANIFEST['sk_'+id];if(m)S.need(m[1]);}};
 function frame(){const g=api.state(),me=api.me(),pl=api.pl();if(!S.ctx)return;
  if(document.hidden){return;}
  hear();
  const hs=api.heroes(),fight=g!=='hub'&&g!=='menu';
  if(fight){for(const h of hs)load(h);if(me)load(me);}else if(g==='hub')S.need('colosseum');
  /* ortam + mekân */
  const m=api.map(),key=g==='hub'?'hub':g==='moba'?'moba':m&&!api.menu()?m.floor:'hub';S.need('amb');const am=AMB[key]||AMB.hub;S.setRoom(m&&fight&&/Kolezyum/.test(m.name)?'arena':ROOMS[key]||'open');for(const [n,v] of am)S.loop('amb_'+n,v);
  if(st.pz!==api.paused()){if(st.pz!=null&&now()-uiAt>60)P(api.paused()?'ui_open':'ui_close',{flat:1});st.pz=api.paused();}
  if(api.paused())return;
  for(const h of hs){/* yarıda kalan döküm */if(h._sv&&h.casting!==h._sv.c){h._sv.v&&h._sv.v.stop(.08);h._sv=null;}
   const w=st.alive.get(h);if(w===false&&h.alive&&api.fight())P('respawn',{x:h.x,z:h.z,mine:h.isMe});st.alive.set(h,h.alive!==false);
   /* eşya ya da müttefikten gelen kalkan; yetenek kendi sesini zaten çalar */if(h.shield>0&&!(h._sh>0)&&now()-(h._ct||-1e9)>700)P('shield_up',{x:h.x,z:h.z,mine:h.isMe,who:h});h._sh=h.shield||0;
   const ds=!!h.dash;if(st.dash.get(h)&&!ds&&h.alive)P('land',{x:h.x,z:h.z,mine:h.isMe,who:h});st.dash.set(h,ds);}
  if(me&&me.cd&&api.fight()&&me.alive){const rd=[];for(let i=0;i<me.cd.length;i++){if(st.cd[i]>0&&me.cd[i]<=0&&api.unlocked(me,i)){const k=api.skillAt(me,i);if(k&&k.cd>=4)rd.push(i);}st.cd[i]=me.cd[i];}
   if(rd.length&&rd.length<3){if(rd.some(i=>i===3||i>=7))P('cd_ult',{flat:1});else P('cd_ready',{flat:1});}
   if(me.hp>0&&me.hp<me.maxHp*.25&&now()-st.beat>1150){st.beat=now();P('low_hp',{flat:1});}}
  /* yaratık homurtusu: seyrek, yalnız yakındaki */
  if(api.fight()&&me&&once('idle',4200)&&Math.random()<.55){const c=api.ents().filter(e=>e.alive&&(e.kind==='camp'||e.kind==='creep')&&Math.hypot(e.x-me.x,e.z-me.z)<15);if(c.length){const e=c[Math.floor(Math.random()*c.length)];P('cr_'+famOf(e)+'_idle',{x:e.x,z:e.z});}}}
 setInterval(()=>{try{frame();}catch(e){if(!H.err){H.err=e;console.warn('SFX',e);}}},70);
 /* ---------- arayüz ---------- */
 const BT='button,.skill,.card,.sb,[role=button]';
 document.addEventListener('pointerover',e=>{if(e.pointerType!=='mouse'||!e.target.closest)return;const b=e.target.closest(BT);if(b&&b!==H._h&&!b.disabled)P('ui_hover',{flat:1});H._h=b;},true);
 document.addEventListener('click',e=>{const b=e.target.closest&&e.target.closest(BT);if(!b)return;const t=now();setTimeout(()=>{if(uiAt<t-5)P('ui_click',{flat:1});},25);},true);
 document.addEventListener('visibilitychange',()=>{if(!S.ctx)return;if(document.hidden)S.ctx.suspend&&S.ctx.suspend();else S.resume();});
 H.settings=[['Yetenek sesleri','vSkill'],['Vuruş ve yaratık','vCombat'],['Adım ve hareket','vMove'],['Ortam sesleri','vAmb'],['Arayüz sesleri','vUI']];
 H.volume=SAVE=>{const u={};for(const [,k] of H.settings){if(SAVE[k]==null)SAVE[k]=1;u[k]=SAVE[k];}S.volume(SAVE.vol==null?.5:SAVE.vol,u);};
 H.audit=()=>{const M=window.SFX_MANIFEST,bad=[];for(const h of api.HEROES())for(const id of[...h.sk,...h.specials])if(!M['sk_'+id])bad.push('sk_'+id);for(const n in ALIAS)if(ALIAS[n]&&!M[ALIAS[n]])bad.push(ALIAS[n]);for(const h in HERO)for(const n of['atk_','bhit_'])if(!M[n+h])bad.push(n+h);return bad;};
 return window.SFXG=H;};
})();
