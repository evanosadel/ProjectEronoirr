/* SFX MOTORU — oyundan bağımsız ses katmanı (WebAudio).
   Ses bankaları <script> ile yüklenir; bu yüzden index.html çift tıklanınca (file://) da, sunucudan da aynı çalışır.
   Zincir: ses -> [filtre] -> yön -> kanal -> kısma (duck) -> toplam -> yapıştırıcı kompresör -> sınırlayıcı -> ses düzeyi */
(function(){
'use strict';
const BASE=(document.currentScript&&document.currentScript.src||'').replace(/[^/]*$/,'')||'assets/audio/';
/* ---------- MERKEZİ AYAR ---------- */
/* öncelik 1 en önemli. ref: sesin yarıya düştüğü uzaklık (oyun birimi). same: aynı sesten en çok kaç tane. gap: aynı sesin tekrar aralığı (ms). pit: perde oynaması. */
const CLASS={
 ultgo:  {bus:'ult',   pri:1,ref:30,same:2,gap:60, pit:.02,duck:.5},
 ulthit: {bus:'ult',   pri:1,ref:32,same:2,gap:60, pit:.02,duck:1,low:1},
 ultzone:{bus:'ult',   pri:1,ref:26,same:2,gap:80, pit:.02,duck:.4},
 alert:  {bus:'alert', pri:1,ref:40,same:1,gap:250,pit:.01,duck:.6},
 alert2: {bus:'alert', pri:1,ref:40,same:1,gap:500,pit:0},
 tell:   {bus:'alert', pri:1,ref:26,same:2,gap:120,pit:.04},
 roar:   {bus:'creature',pri:1,ref:34,same:2,gap:300,pit:.04,duck:.4,low:1},
 hit:    {bus:'skill', pri:2,ref:20,same:3,gap:45, pit:.05,low:1},
 death:  {bus:'combat',pri:2,ref:20,same:3,gap:80, pit:.04},
 crit:   {bus:'combat',pri:2,ref:16,same:2,gap:80, pit:.04},
 hurt:   {bus:'combat',pri:2,ref:14,same:1,gap:220,pit:.05},
 heal:   {bus:'skill', pri:2,ref:18,same:2,gap:80, pit:.02},
 zone:   {bus:'skill', pri:2,ref:16,same:2,gap:80, pit:.03},
 go:     {bus:'skill', pri:3,ref:17,same:3,gap:45, pit:.05},
 skill:  {bus:'skill', pri:3,ref:17,same:2,gap:80, pit:.03},
 mid:    {bus:'skill', pri:3,ref:17,same:2,gap:90, pit:.04},
 cast:   {bus:'skill', pri:3,ref:13,same:2,gap:60, pit:.04},
 basic:  {bus:'combat',pri:3,ref:12,same:3,gap:40, pit:.07},
 swing:  {bus:'combat',pri:3,ref:10,same:3,gap:50, pit:.08},
 mat:    {bus:'combat',pri:3,ref:11,same:3,gap:45, pit:.08},
 crdie:  {bus:'creature',pri:3,ref:13,same:3,gap:80,pit:.08},
 idle:   {bus:'creature',pri:5,ref:10,same:1,gap:900,pit:.08},
 step:   {bus:'move',  pri:4,ref:8, same:4,gap:35, pit:.06},
 move1:  {bus:'move',  pri:3,ref:13,same:2,gap:80, pit:.05},
 effort: {bus:'move',  pri:4,ref:9, same:1,gap:400,pit:.05},
 rustle: {bus:'move',  pri:5,ref:6, same:2,gap:140,pit:.08},
 crowd:  {bus:'amb',   pri:4,ref:42,same:2,gap:200,pit:.04},
 loop:   {bus:'amb',   pri:5,ref:30,same:1,gap:0,  pit:0},
 ui:     {bus:'ui',    pri:2,same:2,gap:40, pit:.02},
 uisoft: {bus:'ui',    pri:3,same:2,gap:60, pit:0},
 uihover:{bus:'ui',    pri:5,same:1,gap:55, pit:.05},
 jingle: {bus:'ui',    pri:1,same:1,gap:300,pit:0,duck:.5}};
/* kanal: taban kazanç, yankı payı, savaş kalabalıklaşınca (0-1 yoğunluk) kısılma dB, ult anında kısılma dB, eq */
const BUS={
 ult:     {g:1,   rev:.16,busy:0,  duck:0},
 alert:   {g:1,   rev:.06,busy:0,  duck:0},
 skill:   {g:.92, rev:.13,busy:-2, duck:-3.5},
 combat:  {g:.80, rev:.08,busy:-3.5,duck:-6},
 creature:{g:.85, rev:.14,busy:-3, duck:-5},
 move:    {g:.72, rev:.05,busy:-9, duck:-10},
 amb:     {g:.60, rev:0,  busy:-7, duck:-7},
 ui:      {g:.85, rev:0,  busy:0,  duck:0}};
/* ayar menüsündeki kaydırıcılar hangi kanalları sürer */
const USER={vSkill:['ult','skill'],vCombat:['combat','creature','alert'],vMove:['move'],vAmb:['amb'],vUI:['ui']};
const ROOM={open:[.9,3200,.55],stone:[1.7,2300,1],hall:[1.4,2800,.8],ice:[1.6,5200,.8],arena:[2.2,2000,.9],small:[.5,2600,.5]};
const MAX=34,PER_WHO=5,FLOOR=.028;

const db=v=>Math.pow(10,v/20),clamp=(v,a,b)=>v<a?a:v>b?b:v,now=()=>performance.now();
let AC=null,B={},glue=null,lim=null,vol=null,rev=null,revG=null,room='',muted=false,userVol=.5,user={},busy=0,duckEnd=0,lastLow=0;
let L={x:0,z:0,fx:0,fz:1};
const V=[],LP={},BUF={},RAW={},ASKED={},lastAt={},bag={},Q=[];let decoding=0;
const ST={played:0,stolen:0,refused:0,far:0,notReady:0,missing:{},peak:0,log:[]};
const man=()=>window.SFX_MANIFEST||{};
const file=(n,v)=>man()[n][2]>1?n+'~'+v:n;

/* ---------- kurulum ---------- */
function build(ac){
 AC=ac;const G=v=>{const g=ac.createGain();g.gain.value=v;return g;};
 const sum=G(1);glue=ac.createDynamicsCompressor();glue.threshold.value=-17;glue.knee.value=8;glue.ratio.value=2.6;glue.attack.value=.014;glue.release.value=.20;
 const trim=G(.4);lim=ac.createDynamicsCompressor();lim.threshold.value=-5;lim.knee.value=0;lim.ratio.value=20;lim.attack.value=.001;lim.release.value=.09;
 /* son güvenlik: -1 dB üstünü yumuşak yuvarlar, sert kırpma olmaz */
 const sh=ac.createWaveShaper(),c=new Float32Array(4097);for(let i=0;i<4097;i++){const x=(i-2048)/2048*2,a=Math.abs(x);c[i]=Math.sign(x)*(a<.72?a:.72+.17*Math.tanh((a-.72)/.17));}sh.curve=c;const pre=G(.8);
 /* toplam denge: alt birikimi azalt, ayrıntıyı aç */
 const lo=ac.createBiquadFilter(),hi=ac.createBiquadFilter();lo.type='lowshelf';lo.frequency.value=130;lo.gain.value=-4;hi.type='highshelf';hi.frequency.value=3000;hi.gain.value=3;
 vol=G(0);sum.connect(lo);lo.connect(hi);hi.connect(glue);glue.connect(trim);trim.connect(lim);lim.connect(pre);pre.connect(sh);sh.connect(vol);vol.connect(ac.destination);
 rev=ac.createConvolver();revG=G(1);rev.connect(revG);revG.connect(sum);
 for(const n in BUS){const b=BUS[n],o=B[n]={inp:G(1),duck:G(1),mix:G(b.g),send:null};let t=o.inp;
  if(n==='combat'){const e=ac.createBiquadFilter();e.type='peaking';e.frequency.value=230;e.Q.value=.8;e.gain.value=-2.5;t.connect(e);t=e;}
  if(n==='move'){const e=ac.createBiquadFilter();e.type='highpass';e.frequency.value=95;t.connect(e);t=e;}
  if(n==='skill'){const e=ac.createBiquadFilter();e.type='peaking';e.frequency.value=3300;e.Q.value=.7;e.gain.value=0;o.eq=e;t.connect(e);t=e;}
  t.connect(o.duck);o.duck.connect(o.mix);o.mix.connect(n==='ui'?trim:sum);
  if(b.rev){o.send=G(b.rev);o.mix.connect(o.send);o.send.connect(rev);}}
 setRoom('open');applyVol(true);
}
function setRoom(n){if(!AC||room===n)return;room=n;const [s,dk,wet]=ROOM[n]||ROOM.open,sr=AC.sampleRate,N=Math.floor(s*sr),b=AC.createBuffer(2,N,sr);let seed=9173;const rnd=()=>{seed=(seed*16807)%2147483647;return seed/1073741824-1;};
 for(let c=0;c<2;c++){const d=b.getChannelData(c);let y=0;const pre=Math.floor(sr*.011);let e=0;for(let i=pre;i<N;i++){const t=i/N,k=1-Math.exp(-6.283*dk*(1-.65*t)/sr);y+=k*(rnd()-y);d[i]=y*Math.exp(-6.2*t);e+=d[i]*d[i];}const q=1/Math.sqrt(e||1);for(let i=0;i<N;i++)d[i]*=q;}
 rev.normalize=false;rev.buffer=b;revG.gain.setTargetAtTime(wet,AC.currentTime,.1);}
function init(){
 if(AC)return true;const C=window.AudioContext||window.webkitAudioContext;if(!C)return false;
 try{build(new C({latencyHint:'interactive'}));}catch(e){try{build(new C());}catch(e2){AC=null;return false;}}
 resume();setInterval(tick,90);need('core');pump();return true;}
function resume(){if(AC&&AC.state==='suspended'){const p=AC.resume();p&&p.catch&&p.catch(()=>{});}}
function applyVol(hard){if(!vol)return;const v=muted?0:Math.pow(clamp(userVol,0,1),1.3);if(hard)vol.gain.value=v;else vol.gain.setTargetAtTime(v,AC.currentTime,.03);
 for(const k in USER)for(const n of USER[k])B[n].mix.gain.setTargetAtTime(BUS[n].g*(user[k]==null?1:user[k]),AC.currentTime,.05);}

/* ---------- bankalar ---------- */
function need(b,cb){if(ASKED[b]){return;}ASKED[b]=1;const s=document.createElement('script');s.src=BASE+'bank/'+b+'.js';s.async=true;s.onerror=()=>{console.warn('SFX: ses bankası bulunamadı:',s.src);};document.head.appendChild(s);}
function bank(b,D){const F=Object.keys(D);for(const f of F)RAW[f]=D[f];/* kahraman bankaları ortam ve kolezyumdan önce açılır */if(b==='amb'||b==='colosseum')Q.push(...F);else Q.unshift(...F);pump();}
function pump(){while(AC&&decoding<3&&Q.length)dec(Q.shift());}
function dec(f){const s=RAW[f];if(!s||BUF[f])return;delete RAW[f];decoding++;const done=()=>{decoding--;setTimeout(pump,0);};
 try{const t=atob(s),n=t.length,u=new Uint8Array(n);for(let i=0;i<n;i++)u[i]=t.charCodeAt(i);AC.decodeAudioData(u.buffer,b=>{BUF[f]=b;done();},()=>{ST.missing[f]='decode';done();});}catch(e){done();}}

/* ---------- çalma ---------- */
/* çeşitleme torbası: hepsi çalınmadan aynısı gelmez, son çalınan art arda gelmez */
function variant(n,c){let b=bag[n];if(!b||!b.l.length){const l=[...Array(c).keys()];for(let i=c-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[l[i],l[j]]=[l[j],l[i]];}if(b&&c>1&&l[l.length-1]===b.p)l.unshift(l.pop());b=bag[n]={l,p:b?b.p:-1};}return b.p=b.l.pop();}
function place(x,z,ref){const dx=x-L.x,dz=z-L.z,d=Math.hypot(dx,dz),q=d/ref;let g=1/(1+q*q*.9+q*.25);if(d<1.2)return[1,0,0];const side=dx*-L.fz+dz*L.fx;return[g,clamp(side/Math.max(9,d),-1,1)*.62,d];}
function kill(v,f){if(v.dead)return;v.dead=1;const t=AC.currentTime;f=f||.025;try{v.g.gain.cancelScheduledValues(t);v.g.gain.setTargetAtTime(0,t,f/3);v.src.stop(t+f+.02);}catch(e){}const i=V.indexOf(v);if(i>=0)V.splice(i,1);}
/* o: x,z konum · ref izlenecek nesne · who sahibi · mine oyuncunun kendi sesi · vol · rate · delay (sn) */
function play(n,o){
 o=o||{};if(!AC||muted)return null;const m=man()[n];if(!m){ST.missing[n]='tanımsız';return null;}
 const C=CLASS[m[0]],t=now();if(t-(lastAt[n]||-1e9)<C.gap&&!o.force)return null;
 const s=o.ref||o,pos=s.x!=null&&s.z!=null&&!o.flat;let g=(o.vol==null?1:o.vol)*(o.mine?1.12:C.bus==='ui'||C.pri===1?1:.80),pan=0,d=0;
 if(pos&&C.ref){const p=place(s.x,s.z,C.ref);g*=p[0];pan=p[1];d=p[2];}else if(o.pan)pan=o.pan;
 if(g<FLOOR){ST.far++;return null;}
 const f=file(n,m[2]>1?variant(n,m[2]):0);let b=BUF[f];if(!b){need(m[1]);ST.notReady++;/* çeşitlemelerden hazır olan varsa onu çal */for(let i=0;i<m[2]&&!b;i++)b=BUF[file(n,i)];if(!b){/* gong, çan, zafer gibi konumsuz sesler banka açılınca kısa gecikmeyle çalar */if(o.flat&&C.pri<=2&&(o.wait|0)<14)setTimeout(()=>play(n,Object.assign({},o,{wait:(o.wait|0)+1,force:1})),90);return null;}}
 /* sınırlar: aynı ses, aynı karakter, toplam */
 let same=null,sc=0,wc=0,wv=null;for(const v of V){if(v.n===n){sc++;if(!same||v.t<same.t)same=v;}if(o.who&&v.who===o.who&&v.pri>=3){wc++;if(!wv||v.pri>wv.pri||(v.pri===wv.pri&&v.t<wv.t))wv=v;}}
 const pri=C.pri;if(sc>=C.same){if(same.lv>g*1.6){ST.refused++;return null;}kill(same);ST.stolen++;}
 if(o.who&&pri>=3&&wc>=PER_WHO){if(wv.pri<pri){ST.refused++;return null;}kill(wv);ST.stolen++;}
 if(V.length>=MAX){let w=null,ws=-1;for(const v of V){const k=v.pri*10+(1-Math.min(1,v.lv))*6+Math.min(3,(t-v.t)/1000);if(v.pri>=pri&&k>ws){ws=k;w=v;}}if(!w){ST.refused++;return null;}kill(w);ST.stolen++;}
 lastAt[n]=t;const T=AC.currentTime,src=AC.createBufferSource(),G=AC.createGain();src.buffer=b;
 src.playbackRate.value=clamp((o.rate||1)*(1+(Math.random()*2-1)*C.pit),.4,2.5);G.gain.value=g*(C.pri>2?.92+Math.random()*.16:1);
 let tail=src;const lpf=d>14?clamp(17000*Math.exp(-(d-14)/16),1500,17000):0;
 /* bas birikimi: üst üste gelen ağır patlamalarda ikincinin altı kesilir */
 let hpf=0;if(C.low){if(t-lastLow<260&&pri>1)hpf=140;else lastLow=t;}else if(t<duckEnd&&pri>=3)hpf=120;
 if(lpf){const q=AC.createBiquadFilter();q.type='lowpass';q.frequency.value=lpf;q.Q.value=.4;tail.connect(q);tail=q;}
 if(hpf){const q=AC.createBiquadFilter();q.type='highpass';q.frequency.value=hpf;q.Q.value=.5;tail.connect(q);tail=q;}
 tail.connect(G);let P=null,out=G;if(AC.createStereoPanner&&(pos||pan)){P=AC.createStereoPanner();P.pan.value=pan;G.connect(P);out=P;}out.connect(B[C.bus].inp);
 const v={n,src,g:G,p:P,pri,who:o.who||null,t,lv:g,ref:pos?s:null,base:pos?g/Math.max(1e-4,place(s.x,s.z,C.ref)[0]):g,R:C.ref,long:b.duration>1.1,stop(fd){kill(v,fd||.06);}};
 V.push(v);src.onended=()=>{const i=V.indexOf(v);if(i>=0)V.splice(i,1);v.dead=1;try{out.disconnect();}catch(e){}};
 src.start(T+(o.delay||0));if(C.duck&&g>.35)duck(C.duck*Math.min(1,g),b.duration,C.bus);
 ST.played++;ST.peak=Math.max(ST.peak,V.length);ST.log.push([Math.round(t),n,+g.toFixed(2),pri]);if(ST.log.length>400)ST.log.splice(0,200);return v;}
/* ult ve kritik uyarılarda alt kanallar kısa süre eğilir, sonra yavaşça döner */
function duck(k,d,from){const T=AC.currentTime,h=Math.min(.55,d*.35);duckEnd=now()+h*1000+250;for(const n in BUS){const b=BUS[n];if(!b.duck||n===from)continue;const g=B[n].duck.gain;g.cancelScheduledValues(T);g.setTargetAtTime(db(b.duck*k+b.busy*busy),T,.018);g.setTargetAtTime(db(b.busy*busy),T+h,.28);}
 const e=B.skill.eq.gain;e.cancelScheduledValues(T);e.setTargetAtTime(-3*k,T,.02);e.setTargetAtTime(0,T+h,.3);}
/* ---------- döngüler (ortam, kalabalık, ejder soluğu) ---------- */
function loop(n,g,pan){let l=LP[n];if(!AC)return;if(!l){if(g<=.01)return;const m=man()[n];if(!m){ST.missing[n]='tanımsız';return;}const b=BUF[file(n,0)];if(!b){need(m[1]);return;}
  const src=AC.createBufferSource(),G=AC.createGain();src.buffer=b;src.loop=true;src.loopEnd=Math.min(b.duration,m[3]);G.gain.value=0;src.connect(G);G.connect(B.amb.inp);src.start(0,Math.random()*m[3]*.8);l=LP[n]={src,g:G};}
 l.want=g;l.seen=now();l.g.gain.setTargetAtTime(g,AC.currentTime,.5);}
function unloop(n){const l=LP[n];if(!l||l.off)return;l.off=1;delete LP[n];l.g.gain.setTargetAtTime(0,AC.currentTime,.35);try{l.src.stop(AC.currentTime+2.2);}catch(e){}}
/* ---------- 90 ms'de bir: yoğunluk, hareket eden kaynaklar ---------- */
function tick(){if(!AC)return;let e=0;for(const v of V)if(v.pri<=3)e+=Math.min(1,v.lv);busy+=(clamp((e-4)/12,0,1)-busy)*.22;
 if(now()>duckEnd)for(const n in BUS)if(BUS[n].busy)B[n].duck.gain.setTargetAtTime(db(BUS[n].busy*busy),AC.currentTime,.2);
 for(const v of V)if(v.long&&v.ref){const p=place(v.ref.x,v.ref.z,v.R);v.lv=v.base*p[0];v.g.gain.setTargetAtTime(v.lv,AC.currentTime,.08);if(v.p)v.p.pan.setTargetAtTime(p[1],AC.currentTime,.08);}
 const t=now();for(const n in LP)if(LP[n].want<=.01&&t-LP[n].seen>800||t-LP[n].seen>2500)unloop(n);}
window.SFX={init,resume,bank,need,play,loop,unloop,setRoom,CLASS,BUS,ST,
 listen(x,z,fx,fz){L.x=x;L.z=z;L.fx=fx;L.fz=fz;},
 volume(v,u){userVol=v;user=u||user;applyVol();},mute(m){muted=m;applyVol();if(m)for(const v of V.slice())kill(v);},
 has:n=>!!man()[n],ready:n=>!!(man()[n]&&BUF[file(n,0)]),bankReady:b=>Object.keys(man()).every(n=>man()[n][1]!==b||BUF[file(n,0)]),
 /* müzik (kaynak/oyun/701): sınırlayıcıdan önce girer; ses düzeyi ve sessiz tuşu onu da yönetir */music(node){node.connect(lim);},
 stopAll(){for(const v of V.slice())kill(v,.12);},
 get voices(){return V.length;},get busy(){return busy;},get ctx(){return AC;},get list(){return V.map(v=>[v.n,v.pri]);},
 /* test: aynı zinciri çevrimdışı bağlamda kurar */_offline(ac){build(ac);},_buf:BUF,_raw:RAW};
/* temel sesler sayfa açılırken iner; ilk tıklamada yalnız çözülmeleri kalır */
need('core');
})();
