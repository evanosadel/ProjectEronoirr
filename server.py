#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gölge Turnuvası — çevrimiçi sunucu (yalnızca Python standart kütüphanesi).

Kullanım:
    python server.py            (varsayılan port 8765)
    python server.py 9000       (farklı port)

Aynı anda hem oyun dosyalarını (http://localhost:8765/) hem de WebSocket
sunucusunu (/ws) sunar. Oyunu bu adresten açarsan istemci otomatik bağlanır.
"""
import asyncio, base64, hashlib, json, mimetypes, os, random, re, secrets, struct, sys, time
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
HOST = os.environ.get('GOLGE_HOST', '0.0.0.0')
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get('GOLGE_PORT', '8765'))
GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'
HEROES = {'kahin', 'ruzgar', 'simsek', 'kor', 'buz', 'dag', 'gelen', 'zumrut', 'berserk', 'forsaken'}
CODE_CHARS = 'ABCDEFGHJKLMNPQRSTUVWXYZ'
MAX_PLAYERS = 6
MATCH_TARGET = 5
MATCH_TIME = int(os.environ.get('GOLGE_MAC_SURE', '180'))
MATCH_VOID = float(os.environ.get('GOLGE_MAC_SAYILMAZ', '60'))   # bundan kısa süren maçta terk puan yazdırmaz (karsi_hamle.json · puan.terkSayilmaz)
HUB_BOUNDS = (-190.0, 51.0, -84.0, 54.0)

mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('image/png', '.png')
mimetypes.add_type('image/jpeg', '.jpg')
mimetypes.add_type('image/svg+xml', '.svg')
mimetypes.add_type('audio/wav', '.wav')
mimetypes.add_type('audio/mpeg', '.mp3')
mimetypes.add_type('text/css', '.css')


class Client:
    __slots__ = ('id', 'ws', 'name', 'hero', 'room', 'x', 'z', 'hello', 'closed', 'wid', 'look', 'emo_t', 'own_duel', 'lig_t')

    def __init__(self, ws):
        self.id = secrets.token_hex(4)
        self.ws = ws
        self.name = 'Gezgin'
        self.hero = 'ruzgar'
        self.room = None
        self.x = 0.0
        self.z = 8.0
        self.hello = False
        self.closed = False
        self.wid = None      # cüzdan kimliği (jetonun özeti)
        self.look = {}
        self.emo_t = 0.0
        self.own_duel = 0.0
        self.lig_t = {}

    async def send(self, obj):
        if self.closed:
            return
        try:
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')))
        except Exception:
            self.closed = True


class WS:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.lock = asyncio.Lock()
        self.closed = False

    async def send_text(self, text):
        await self.send_frame(text.encode('utf-8'), 1)

    async def send_frame(self, data, opcode=1):
        if self.closed:
            return
        n = len(data)
        b0 = 0x80 | opcode
        if n < 126:
            hdr = bytes((b0, n))
        elif n < 65536:
            hdr = bytes((b0, 126)) + struct.pack('>H', n)
        else:
            hdr = bytes((b0, 127)) + struct.pack('>Q', n)
        async with self.lock:
            try:
                self.writer.write(hdr + data)
                await self.writer.drain()
            except Exception:
                self.closed = True

    async def close(self, code=1000):
        if self.closed:
            return
        try:
            await self.send_frame(struct.pack('>H', code), 8)
        except Exception:
            pass
        self.closed = True
        try:
            self.writer.close()
        except Exception:
            pass


# ---------------------------------------------------------------- durum
clients = {}          # id -> Client
rooms = {}            # code -> room dict
hub_dirty = True


def room_players(room):
    return [room['players'][pid] for pid in room['order'] if pid in room['players']]


def room_public(room):
    return {'code': room['code'], 'host': room['host'], 'state': room['state'], 'players': room_players(room)}


def rooms_public():
    out = []
    for r in rooms.values():
        ps = room_players(r)
        out.append({'code': r['code'], 'state': r['state'], 'count': len(ps), 'names': [p['name'] for p in ps]})
    return out


async def broadcast(obj, only=None, skip=None):
    data = json.dumps(obj, ensure_ascii=False, separators=(',', ':'))
    for c in list(clients.values()):
        if not c.hello or c.closed:
            continue
        if only is not None and c.id not in only:
            continue
        if skip is not None and c.id in skip:
            continue
        try:
            await c.ws.send_text(data)
        except Exception:
            c.closed = True


async def broadcast_rooms():
    global hub_dirty
    hub_dirty = True
    await broadcast({'t': 'rooms', 'rooms': rooms_public()}, only={c.id for c in clients.values() if not c.room})


async def broadcast_room(room):
    global hub_dirty
    hub_dirty = True
    await broadcast({'t': 'room', 'room': room_public(room)}, only=set(room['players'].keys()))


async def broadcast_hub(force=False):
    global hub_dirty
    if not force and not hub_dirty:
        return
    hub_dirty = False
    players = [{'id': c.id, 'name': c.name, 'hero': c.hero, 'x': round(c.x, 2), 'z': round(c.z, 2), 'room': c.room, 'look': c.look} for c in clients.values() if c.hello and not c.closed]
    await broadcast({'t': 'hub', 'players': players})


def new_code():
    for _ in range(200):
        code = ''.join(secrets.choice(CODE_CHARS) for _ in range(4))
        if code not in rooms:
            return code
    return secrets.token_hex(2).upper()


def leave_room(c):
    if not c.room:
        return
    room = rooms.get(c.room)
    c.room = None
    if not room:
        return
    room['players'].pop(c.id, None)
    if c.id in room['order']:
        room['order'].remove(c.id)
    if not room['players']:
        rooms.pop(room['code'], None)
    else:
        if room['host'] == c.id:
            room['host'] = room['order'][0]
        if len(room['players']) == 1:
            room['state'] = 'lobby'
            for p in room['players'].values():
                p['ready'] = False
    return room


# ---------------------------------------------------------------- çevrimiçi maçın hakemi
# Öldürmeyi ölen oyuncu bildirir ('oldum'); sayımı, süreyi ve kazananı sunucu belirler, bu yüzden herkes aynı sonucu görür.
maclar = {}                # maç kimliği -> kayıt; bağlantısı kopan oyuncu dönünce sonucunu buradan öğrenir
MAC_SAKLA = 500


def mac_basla(room):
    ps = room_players(room)
    wid = [clients[p['id']].wid for p in ps if p['id'] in clients]
    mac = {'id': secrets.token_hex(8), 'team': {p['id']: p['team'] for p in ps}, 'sayi': {p['id']: [0, 0] for p in ps},
           'cikan': {}, 't0': time.monotonic(), 'son': None,
           # aynı tarayıcının iki sekmesi birbirine puan kazandıramaz
           'puan': None not in wid and len(set(wid)) == len(ps)}
    maclar[mac['id']] = mac
    while len(maclar) > MAC_SAKLA:
        maclar.pop(next(iter(maclar)))
    room['mac'] = mac
    mac['saat'] = asyncio.create_task(mac_saati(mac))
    return mac


def mac_kalan(mac):
    return {i for i in mac['team'] if i not in mac['cikan']}


async def mac_saati(mac):
    await asyncio.sleep(MATCH_TIME)
    k = [sum(v[0] for i, v in mac['sayi'].items() if mac['team'][i] == t) for t in (0, 1)]
    await mac_bitir(mac, -1 if k[0] == k[1] else 0 if k[0] > k[1] else 1, 'sure')


async def mac_bitir(mac, kazanan, neden):
    if mac['son']:
        return
    sayilir = mac['puan'] and (neden != 'ayrildi' or time.monotonic() - mac['t0'] >= MATCH_VOID)
    mac['son'] = {'t': 'macson', 'id': mac['id'], 'kazanan': kazanan, 'neden': neden, 'sayi': mac['sayi'], 'puan': sayilir}
    if neden != 'sure':
        mac['saat'].cancel()
    await broadcast(mac['son'], only=mac_kalan(mac))


async def mac_oldu(mac, olen, by):
    if mac['son'] or olen not in mac_kalan(mac):
        return
    mac['sayi'][olen][1] += 1
    sayildi = isinstance(by, str) and by in mac['team'] and mac['team'][by] != mac['team'][olen]
    if sayildi:
        mac['sayi'][by][0] += 1
    await broadcast({'t': 'skor', 'id': mac['id'], 'sayi': mac['sayi'], 'by': by if sayildi else None, 'olen': olen,
                     'kalan': round(MATCH_TIME - (time.monotonic() - mac['t0']), 1)}, only=mac_kalan(mac))
    if sayildi and mac['sayi'][by][0] >= MATCH_TARGET:
        await mac_bitir(mac, mac['team'][by], 'hedef')


async def mac_cikti(mac, cid):
    """Oyuncu odadan ayrıldı ya da bağlantısı koptu. Takımı boşalırsa maç öteki takımın olur."""
    if not mac or mac['son'] or cid not in mac_kalan(mac):
        return
    mac['cikan'][cid] = time.monotonic() - mac['t0']
    takim = {mac['team'][i] for i in mac_kalan(mac)}
    if len(takim) < 2:
        await mac_bitir(mac, takim.pop() if takim else -1, 'ayrildi')


def mac_sonucu(m):
    """Maçtan ayrılmış ya da sonucu görememiş oyuncuya: ne yazılmalı? Sunucu maçı bilmiyorsa kimse ceza almaz."""
    mac, cid = maclar.get(m.get('id')), m.get('cid')
    o = {'t': 'macne', 'id': m.get('id'), 's': 'yok'}
    if mac and cid in mac['team']:
        if cid in mac['cikan']:
            o['s'] = 'terk' if mac['puan'] and mac['cikan'][cid] >= MATCH_VOID else 'yok'
        elif not mac['son']:
            o['s'] = 'suruyor'
        elif mac['son']['puan']:
            k = mac['son']['kazanan']
            o['s'] = 'b' if k < 0 else 'g' if k == mac['team'][cid] else 'y'
            t = mac['team'][cid]
            o['fark'] = sum(v[0] if mac['team'][i] == t else -v[0] for i, v in mac['sayi'].items())
    return o


async def odadan_cik(c):
    mac = (rooms.get(c.room) or {}).get('mac') if c.room else None
    old = leave_room(c)
    await mac_cikti(mac, c.id)
    return old


# ---------------------------------------------------------------- Kor cüzdanı
# Bakiye yalnızca burada değişir; istemci sadece istek gönderir.
WALLET_FILE = Path(os.environ.get('GOLGE_WALLETS', str(ROOT / 'wallets.json')))
IMPORT_CAP = 2000          # çevrimdışı bakiyenin ilk bağlantıda taşınabilecek üst sınırı (bir kez)
EARN_ONE = 500             # tek seferde bildirilebilecek en yüksek kazanç
EARN_BUCKET = 900.0        # kazanç kovası: en fazla bu kadar birikir
EARN_RATE = 600.0 / 3600   # saniyede dolum (saatte 600 Kor)
BET_STEPS = (10, 25, 50, 100, 200)
EMOTES = {'sevinc', 'zafer', 'takla', 'hadi', 'pelerin', 'alkis', 'yumruk', 'saskin', 'isaret', 'meydan', 'uzgun', 'selam', 'korku', 'haykir'}
PAID_EMOTES = {'haykir', 'selam', 'uzgun'}
try:
    PRICES = json.loads((ROOT / 'assets' / 'prices.json').read_text('utf-8'))
except Exception:
    PRICES = {}
wallets = {}
wallet_dirty = False


def load_wallets():
    global wallets, wallet_dirty
    try:
        wallets = json.loads(WALLET_FILE.read_text('utf-8'))
    except FileNotFoundError:
        wallets = {}
    except Exception as e:
        # bozuk dosyanın üstüne yazma; kenara al
        try:
            WALLET_FILE.rename(WALLET_FILE.with_suffix('.bozuk-%d' % int(time.time())))
        except Exception:
            pass
        print('[cüzdan] dosya okunamadı:', repr(e))
        wallets = {}
    for w in wallets.values():      # yarım kalmış bahisler iade edilir
        b = w.pop('bet', None)
        if b:
            w['k'] += b['n']
            w.setdefault('h', []).insert(0, {'n': b['n'], 'r': b['n'], 'a': b.get('a', ''), 'b': b.get('b', ''), 's': b['s'], 'w': -1})
            wallet_dirty = True


def save_wallets():
    global wallet_dirty
    if not wallet_dirty:
        return
    wallet_dirty = False
    try:
        tmp = WALLET_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(wallets, ensure_ascii=False, separators=(',', ':')), 'utf-8')
        os.replace(tmp, WALLET_FILE)
    except Exception as e:
        wallet_dirty = True
        print('[cüzdan] yazılamadı:', repr(e))


# ---------- liderlik tablosu: Arena ve Gölge Fetih ayrı, yalnız bu sunucuda ----------
# Puanı oyuncunun bilgisayarı hesaplayıp bildirir; burada yalnız biçimi ve hızı denetlenir.
# Herkese açık bir tablo için maçın sunucuda oynanması ya da doğrulanması gerekir.
LIG_FILE = Path(os.environ.get('GOLGE_LIG', str(WALLET_FILE.with_name('wallets.lig.json'))))
LIG_MOD = ('arena', 'fetih')
LIG_TOP = 100
lig = {m: {} for m in LIG_MOD}


def load_lig():
    try:
        d = json.loads(LIG_FILE.read_text('utf-8'))
        for m in LIG_MOD:
            lig[m] = {k: v for k, v in d.get(m, {}).items() if isinstance(v, dict) and type(v.get('p')) is int}
    except FileNotFoundError:
        pass
    except Exception as e:
        print('[lig] okunamadı:', repr(e))


def save_lig():
    try:
        tmp = LIG_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(lig, ensure_ascii=False, separators=(',', ':')), 'utf-8')
        os.replace(tmp, LIG_FILE)
    except Exception as e:
        print('[lig] yazılamadı:', repr(e))


def lig_public(c):
    out = {'t': 'lig'}
    for m in LIG_MOD:
        top = sorted(lig[m].items(), key=lambda q: -q[1]['p'])[:LIG_TOP]
        out[m] = [dict(v, ben=1) if k == c.wid else v for k, v in top]
    return out


async def set_puan(c, m):
    mod = m.get('mod')
    if not c.wid or mod not in LIG_MOD:
        return
    now = time.monotonic()
    if now - c.lig_t.get(mod, -99.0) < 3.0:
        return
    v = [m.get(k) for k in ('p', 'g', 'm', 'b')]
    if any(type(q) is not int or q < 0 for q in v) or v[0] > 9999 or max(v[1:]) > 99999 or m.get('h') not in HEROES:
        return
    c.lig_t[mod] = now
    row = {'ad': c.name, 'h': m['h'], 'p': v[0], 'g': v[1], 'm': v[2], 'b': v[3]}
    if lig[mod].get(c.wid) != row:
        lig[mod][c.wid] = row
        save_lig()
    for q in list(clients.values()):
        if q.hello:
            await q.send(lig_public(q))


def attach_wallet(c, m):
    global wallet_dirty
    tok = m.get('tok')
    if not isinstance(tok, str) or not re.fullmatch(r'[A-Za-z0-9_-]{24,64}', tok):
        return
    wid = hashlib.sha256(tok.encode()).hexdigest()
    if wid not in wallets:
        k = m.get('kor')
        k = k if type(k) is int else 0
        wallets[wid] = {'k': max(0, min(IMPORT_CAP, k)), 'own': [], 'e': EARN_BUCKET, 'et': time.time(), 'h': []}
        own = m.get('own')
        if isinstance(own, list):
            wallets[wid]['own'] = sorted({o for o in own[:200] if isinstance(o, str) and o in PRICES})
        wallet_dirty = True
    c.wid = wid


def wal(c):
    return wallets.get(c.wid) if c.wid else None


def owns(c, cat, iid):
    w = wal(c)
    return bool(w and (cat + ':' + iid) in w['own'])


async def send_wallet(c, **extra):
    w = wal(c)
    if w:
        await c.send(dict({'t': 'wallet', 'k': w['k'], 'own': w['own'], 'h': w['h'][:12], 'bet': w.get('bet')}, **extra))


async def earn(c, m):
    global wallet_dirty
    w = wal(c)
    n = m.get('n')
    if not w or type(n) is not int or n <= 0:
        return
    now = time.time()
    w['e'] = min(EARN_BUCKET, w['e'] + max(0.0, now - w['et']) * EARN_RATE)
    w['et'] = now
    n = int(min(n, EARN_ONE, w['e']))
    w['e'] -= n
    w['k'] += n
    wallet_dirty = True
    await send_wallet(c)


async def buy_item(c, m):
    global wallet_dirty
    w = wal(c)
    key = '%s:%s' % (m.get('cat'), m.get('id'))
    if not w:
        return
    price = PRICES.get(key)
    if not isinstance(price, int):
        return await send_wallet(c, err='Böyle bir ürün yok.')
    if key in w['own']:
        return await send_wallet(c)
    if w['k'] < price:
        return await send_wallet(c, err='Yeterli Kor yok.')
    w['k'] -= price
    w['own'].append(key)
    wallet_dirty = True
    await send_wallet(c, got=key)


# ---------------------------------------------------------------- Kolezyum düellosu
T_BET, T_INTRO, T_WIN, T_REST = [float(x) for x in os.environ.get('GOLGE_DUEL', '45,9,11,8').split(',')]
HOUSE = 0.94
rng = random.SystemRandom()
record = {h: [0, 0] for h in HEROES}
duel = {'n': 0, 'ph': 'rest', 't0': 0.0, 'dur': 1.0}


def simulate(fa, fb, r):
    """Bir dövüş üretir: [(an, saldıran, tür, hasar)], kazanan."""
    hp, t, ev, f = [100.0, 100.0], 1.2, [], (fa, fb)
    mom = 0.0
    while True:
        p = f[0] / (f[0] + f[1]) + mom
        w = 0 if r.random() < p else 1
        k = r.random()
        kind = 'c' if k < .12 else 'd' if k < .27 else 's' if k < .45 else 'h' if k < .62 else 'n'
        dmg = 0
        if kind in 'nhs':
            dmg = round({'n': r.uniform(4, 9), 'h': r.uniform(9, 16), 's': r.uniform(12, 21)}[kind] * f[w] ** 1.5)
            hp[1 - w] = max(0, hp[1 - w] - dmg)
            mom = max(-.12, min(.12, mom + (.03 if w == 0 else -.03)))
        ev.append([round(t, 2), w, kind, dmg])
        if hp[1 - w] <= 0:
            return ev, w
        t += {'n': r.uniform(.9, 1.5), 'h': r.uniform(1.5, 2.2), 's': r.uniform(2.0, 2.8), 'd': r.uniform(1.0, 1.6), 'c': r.uniform(1.3, 1.9)}[kind]


def duel_public():
    d = duel
    o = {'t': 'duel', 'now': time.time(), 'n': d['n'], 'ph': d['ph'], 'el': round(time.monotonic() - d['t0'], 2), 'dur': d['dur']}
    if d['n']:
        o.update(a=d['a'], b=d['b'], o=d['o'], ra=record[d['a']], rb=record[d['b']])
    if d['ph'] in ('fight', 'win') and 'tl' in d:   # zaman çizelgesi ancak bahisler kapandıktan sonra gider
        o['tl'] = d['tl']
    if d['ph'] == 'win':
        o['w'] = d['w']
    return o


async def duel_phase(ph, dur):
    duel.update(ph=ph, t0=time.monotonic(), dur=dur)
    await broadcast(duel_public())
    await asyncio.sleep(dur)


async def place_bet(c, m):
    global wallet_dirty
    w = wal(c)
    if not w:
        return await c.send({'t': 'wallet', 'err': 'Cüzdan bulunamadı.'})
    n, s = m.get('n'), m.get('s')
    if duel['ph'] != 'bet' or m.get('id') != duel['n']:
        return await send_wallet(c, err='Bahisler kapandı.')
    if c.own_duel > time.monotonic():
        return await send_wallet(c, err='Kendi düellon sürerken bahis oynayamazsın.')
    if type(n) is not int or n not in BET_STEPS or type(s) is not int or s not in (0, 1):
        return await send_wallet(c, err='Geçersiz bahis.')
    if w.get('bet'):
        return await send_wallet(c, err='Bu düelloya zaten bahis koydun.')
    if w['k'] < n:
        return await send_wallet(c, err='Yeterli Kor yok.')
    w['k'] -= n
    w['bet'] = {'id': duel['n'], 's': s, 'n': n, 'o': duel['o'][s], 'a': duel['a'], 'b': duel['b']}
    wallet_dirty = True
    save_wallets()
    await send_wallet(c)


async def settle():
    """Sonuç ödemesi: her bahis tam olarak bir kez, kayıttan silinerek ödenir."""
    global wallet_dirty
    for wid, w in list(wallets.items()):
        b = w.pop('bet', None)
        if not b:
            continue
        pay = int(b['n'] * b['o']) if b['s'] == duel['w'] else 0
        w['k'] += pay
        w['h'].insert(0, {'n': b['n'], 'r': pay, 'a': b['a'], 'b': b['b'], 's': b['s'], 'w': duel['w']})
        del w['h'][20:]
        wallet_dirty = True
        for c in list(clients.values()):
            if c.wid == wid and not c.closed:
                await send_wallet(c, paid={'n': b['n'], 'r': pay})
    save_wallets()


async def duel_loop():
    while True:
        try:
            a, b = rng.sample(sorted(HEROES), 2)
            fa, fb = rng.uniform(.86, 1.16), rng.uniform(.86, 1.16)
            pa = sum(1 for _ in range(500) if simulate(fa, fb, rng)[1] == 0) / 500
            pa = max(.12, min(.88, pa))
            duel.pop('tl', None)
            duel.pop('w', None)
            duel.update(n=int(time.time()), a=a, b=b, o=[round(HOUSE / pa, 2), round(HOUSE / (1 - pa), 2)])
            await duel_phase('bet', T_BET)
            # sonuç, bahis penceresi kapandıktan SONRA çekilir: önceden bilinemez
            duel['ph'] = 'intro'
            tl, w = simulate(fa, fb, rng)
            duel['w'] = w
            await duel_phase('intro', T_INTRO)
            duel['tl'] = tl
            await duel_phase('fight', tl[-1][0] + 1.6)
            record[a][0 if w == 0 else 1] += 1
            record[b][0 if w == 1 else 1] += 1
            await settle()
            await duel_phase('win', T_WIN)
            await duel_phase('rest', T_REST)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print('[düello]', repr(e))
            await asyncio.sleep(3)


async def wallet_ticker():
    while True:
        await asyncio.sleep(5)
        save_wallets()


async def handle_client_msg(c, m):
    global hub_dirty
    if not isinstance(m, dict):
        return
    t = m.get('t')
    if t == 'hello':
        name = str(m.get('name') or '').strip()[:16] or ('Gezgin' + c.id[:3].upper())
        hero = m.get('hero') if m.get('hero') in HEROES else 'ruzgar'
        c.name = name
        c.hero = hero
        c.hello = True
        await c.ws.send_text(json.dumps({'t': 'welcome', 'id': c.id, 'name': c.name}, ensure_ascii=False))
        await c.ws.send_text(json.dumps({'t': 'rooms', 'rooms': rooms_public()}, ensure_ascii=False))
        hub_dirty = True
        attach_wallet(c, m)
        await send_wallet(c)
        await c.send(duel_public())
        await c.send(lig_public(c))
        return
    if not c.hello:
        await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Önce merhaba de.'}, ensure_ascii=False))
        return
    if t == 'list':
        await c.ws.send_text(json.dumps({'t': 'rooms', 'rooms': rooms_public()}, ensure_ascii=False))
    elif t == 'chat':
        text = str(m.get('text') or '').strip()[:160]
        if text:
            await broadcast({'t': 'chat', 'from': c.id, 'name': c.name, 'text': text})
    elif t == 'emote':
        e = str(m.get('e') or '')
        now = time.monotonic()
        if e in EMOTES and now - c.emo_t >= 1.0 and (e not in PAID_EMOTES or owns(c, 'emo', e)):
            c.emo_t = now
            await broadcast({'t': 'emote', 'from': c.id, 'e': e}, skip={c.id})
    elif t == 'look':
        d = m.get('d')
        if isinstance(d, dict):
            c.look = {k: d[k] for k in ('wing', 'cape', 'en', 'wep', 'au', 'tit') if isinstance(d.get(k), str) and re.fullmatch(r'[a-z0-9_]{1,16}', d[k])}
            for k in ('au', 'tit'):
                if k in c.look and not owns(c, k, c.look[k]):
                    del c.look[k]
            hub_dirty = True
    elif t == 'macne':
        await c.send(mac_sonucu(m))
    elif t == 'puan':
        await set_puan(c, m)
    elif t == 'bet':
        await place_bet(c, m)
    elif t == 'buy':
        await buy_item(c, m)
    elif t == 'earn':
        await earn(c, m)
    elif t == 'ownduel':
        # oyuncu kendi düellosuna giriyor: sürerken bahis kabul edilmez
        c.own_duel = time.monotonic() + 240 if m.get('on') else 0.0
    elif t == 'pos':
        try:
            x, z = float(m.get('x', 0)), float(m.get('z', 8))
        except Exception:
            return
        if abs(x - c.x) > 0.01 or abs(z - c.z) > 0.01:
            c.x = max(HUB_BOUNDS[0], min(HUB_BOUNDS[1], x))
            c.z = max(HUB_BOUNDS[2], min(HUB_BOUNDS[3], z))
            hub_dirty = True
    elif t == 'create':
        if c.room:
            old = await odadan_cik(c)
            if old:
                await broadcast_room(old)
        hero = m.get('hero') if m.get('hero') in HEROES else c.hero
        c.hero = hero
        code = new_code()
        room = {'code': code, 'host': c.id, 'state': 'lobby', 'order': [c.id], 'players': {c.id: {'id': c.id, 'name': c.name, 'hero': hero, 'team': 0, 'ready': False}}}
        rooms[code] = room
        c.room = code
        await c.ws.send_text(json.dumps({'t': 'room', 'room': room_public(room)}, ensure_ascii=False))
        await broadcast_room(room)
        await broadcast_rooms()
    elif t == 'join':
        if c.room:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Zaten bir odadasın.'}, ensure_ascii=False))
            return
        code = str(m.get('code') or '').strip().upper()
        room = rooms.get(code)
        if not room:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': code + ' kodlu oda bulunamadı.'}, ensure_ascii=False))
            return
        if room['state'] == 'play':
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Bu odada maç sürüyor.'}, ensure_ascii=False))
            return
        if len(room['players']) >= MAX_PLAYERS:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Oda dolu (en fazla 6 savaşçı).'}, ensure_ascii=False))
            return
        hero = m.get('hero') if m.get('hero') in HEROES else c.hero
        c.hero = hero
        n0 = sum(1 for p in room['players'].values() if p['team'] == 0)
        n1 = sum(1 for p in room['players'].values() if p['team'] == 1)
        team = 0 if n0 <= n1 else 1
        room['players'][c.id] = {'id': c.id, 'name': c.name, 'hero': hero, 'team': team, 'ready': False}
        room['order'].append(c.id)
        c.room = code
        await broadcast_room(room)
        await broadcast_rooms()
    elif t == 'pick':
        room = rooms.get(c.room)
        if not room or c.id not in room['players'] or room['state'] == 'play':
            return
        p = room['players'][c.id]
        if m.get('hero') in HEROES:
            p['hero'] = m['hero']
            c.hero = m['hero']
            hub_dirty = True
        if m.get('team') in (0, 1):
            p['team'] = int(m['team'])
        await broadcast_room(room)
    elif t == 'ready':
        room = rooms.get(c.room)
        if not room or c.id not in room['players']:
            return
        room['players'][c.id]['ready'] = bool(m.get('v'))
        await broadcast_room(room)
    elif t == 'start':
        room = rooms.get(c.room)
        if not room or c.id not in room['players']:
            return
        if room['host'] != c.id:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Savaşı yalnızca oda sahibi başlatabilir.'}, ensure_ascii=False))
            return
        if len(room['players']) < 2:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Başlamak için en az 2 savaşçı gerekli.'}, ensure_ascii=False))
            return
        if room['state'] == 'play':
            return
        ps = room_players(room)
        n0 = sum(1 for p in ps if p['team'] == 0)
        n1 = sum(1 for p in ps if p['team'] == 1)
        if n0 == 0 or n1 == 0 or abs(n0 - n1) > 1:
            # takımları dengeli dağıt (host mavi başlar)
            order = [room['host']] + [pid for pid in room['order'] if pid != room['host']]
            for i, pid in enumerate(order):
                room['players'][pid]['team'] = i % 2
            await broadcast_room(room)
        for p in room['players'].values():
            p['ready'] = False
        room['state'] = 'play'
        ps = room_players(room)
        mac = mac_basla(room)
        await broadcast({'t': 'start', 'target': MATCH_TARGET, 'time': MATCH_TIME, 'players': ps, 'room': room['code'], 'mac': mac['id'], 'puan': mac['puan']}, only=set(room['players'].keys()))
        await broadcast_room(room)
        await broadcast_rooms()
    elif t == 'reset':
        room = rooms.get(c.room)
        if not room or c.id not in room['players']:
            return
        if room.get('mac') and not room['mac']['son']:
            return      # maç sürerken bir oyuncu odayı herkes için sıfırlayamaz; ayrılma 'leave' ile gelir
        room['state'] = 'lobby'
        for p in room['players'].values():
            p['ready'] = False
        await broadcast_room(room)
        await broadcast_rooms()
    elif t == 'leave':
        old = await odadan_cik(c)
        await c.ws.send_text(json.dumps({'t': 'left'}, ensure_ascii=False))
        if old and old['code'] in rooms:
            await broadcast_room(old)
        await broadcast_rooms()
        hub_dirty = True
    elif t == 'relay':
        room = rooms.get(c.room)
        if not room or c.id not in room['players']:
            return
        data = {'t': 'relay', 'from': c.id, 'room': room['code'], 'd': m.get('d')}
        await broadcast(data, only=set(room['players'].keys()), skip={c.id})
        d = m.get('d')
        if isinstance(d, dict) and d.get('k') == 'oldum' and room.get('mac'):
            await mac_oldu(room['mac'], c.id, d.get('by'))


async def ws_session(ws, first=b''):
    c = Client(ws)
    clients[c.id] = c
    buf = bytearray(first)
    frag = bytearray()
    frag_op = 0
    try:
        while not ws.closed:
            # tamponu işle
            while True:
                if len(buf) < 2:
                    break
                b0, b1 = buf[0], buf[1]
                fin = b0 & 0x80
                op = b0 & 0x0F
                masked = b1 & 0x80
                ln = b1 & 0x7F
                idx = 2
                if ln == 126:
                    if len(buf) < 4:
                        idx = -1
                    else:
                        ln = struct.unpack('>H', bytes(buf[2:4]))[0]
                        idx = 4
                elif ln == 127:
                    if len(buf) < 10:
                        idx = -1
                    else:
                        ln = struct.unpack('>Q', bytes(buf[2:10]))[0]
                        idx = 10
                if idx < 0:
                    break
                mask = None
                if masked:
                    if len(buf) < idx + 4:
                        break
                    mask = bytes(buf[idx:idx + 4])
                    idx += 4
                if len(buf) < idx + ln:
                    break
                payload = bytes(buf[idx:idx + ln])
                del buf[:idx + ln]
                if masked and payload:
                    payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
                if op == 8:  # close
                    await ws.close(1000)
                    return
                if op == 9:  # ping
                    await ws.send_frame(payload, 10)
                    continue
                if op == 10:
                    continue
                if op in (1, 2):
                    if fin:
                        if op == 1:
                            await dispatch(c, payload)
                    else:
                        frag = bytearray(payload)
                        frag_op = op
                elif op == 0:
                    frag += payload
                    if fin and frag_op == 1:
                        await dispatch(c, bytes(frag))
                        frag = bytearray()
            if ws.closed:
                break
            try:
                chunk = await ws.reader.read(65536)
            except Exception:
                break
            if not chunk:
                break
            buf += chunk
    finally:
        c.closed = True
        ws.closed = True
        clients.pop(c.id, None)
        old = await odadan_cik(c)
        global hub_dirty
        hub_dirty = True
        try:
            ws.writer.close()
        except Exception:
            pass
        if old and old['code'] in rooms:
            await broadcast_room(old)
        await broadcast_rooms()
        await broadcast_hub(True)


async def dispatch(c, payload):
    try:
        m = json.loads(payload.decode('utf-8'))
    except Exception:
        return
    try:
        await handle_client_msg(c, m)
    except Exception as e:  # sunucu çökmesin
        print('[hata]', repr(e))
        try:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Sunucu hatası.'}, ensure_ascii=False))
        except Exception:
            pass


# ---------------------------------------------------------------- HTTP
def content_type(path):
    ct = mimetypes.guess_type(str(path))[0] or 'application/octet-stream'
    if ct.startswith('text/') or ct in ('application/javascript', 'application/json', 'image/svg+xml'):
        ct += '; charset=utf-8'
    return ct


async def http_response(writer, status, body=b'', ctype='text/plain; charset=utf-8', head=False, extra=''):
    reason = {200: 'OK', 400: 'Bad Request', 404: 'Not Found', 405: 'Method Not Allowed', 500: 'Internal Server Error'}.get(status, 'OK')
    hdr = 'HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\nConnection: close\r\nCache-Control: no-cache\r\n%s\r\n' % (status, reason, ctype, len(body), extra)
    writer.write(hdr.encode('latin-1'))
    if not head and body:
        writer.write(body)
    try:
        await writer.drain()
    except Exception:
        pass


def safe_path(url_path):
    p = unquote(url_path.split('?', 1)[0])
    if p in ('', '/'):
        p = '/index.html'
    rel = p.lstrip('/').replace('\\', '/')
    target = (ROOT / rel).resolve()
    try:
        target.relative_to(ROOT)
    except Exception:
        return None
    if target.is_dir():
        target = target / 'index.html'
    return target


async def serve_http(reader, writer, method, url, headers, head=False):
    if method not in ('GET', 'HEAD'):
        await http_response(writer, 405, b'Method Not Allowed')
        return
    target = safe_path(url)
    if target is None or not target.is_file() or target.name.startswith('wallets.') or target == WALLET_FILE.resolve():
        await http_response(writer, 404, 'Bulunamadı'.encode('utf-8'))
        return
    try:
        data = target.read_bytes()
    except Exception:
        await http_response(writer, 500, b'Read error')
        return
    await http_response(writer, 200, data, content_type(target), head=head)


async def handle_conn(reader, writer):
    try:
        try:
            raw = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=15)
        except Exception:
            writer.close()
            return
        if len(raw) > 65536:
            writer.close()
            return
        text = raw.decode('latin-1', 'replace')
        lines = text.split('\r\n')
        parts = lines[0].split(' ')
        if len(parts) < 2:
            writer.close()
            return
        method, url = parts[0].upper(), parts[1]
        headers = {}
        for ln in lines[1:]:
            if ':' in ln:
                k, v = ln.split(':', 1)
                headers[k.strip().lower()] = v.strip()
        if headers.get('upgrade', '').lower() == 'websocket' and 'sec-websocket-key' in headers:
            key = headers['sec-websocket-key']
            accept = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
            writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + accept + '\r\n\r\n').encode())
            await writer.drain()
            ws = WS(reader, writer)
            await ws_session(ws)
            return
        await serve_http(reader, writer, method, url, headers, head=(method == 'HEAD'))
        try:
            writer.close()
        except Exception:
            pass
    except Exception as e:
        print('[bağlantı hatası]', repr(e))
        try:
            writer.close()
        except Exception:
            pass


async def hub_ticker():
    while True:
        await asyncio.sleep(0.35)
        try:
            await broadcast_hub()
        except Exception:
            pass


async def main():
    server = await asyncio.start_server(handle_conn, HOST, PORT, reuse_address=True)
    print('=' * 62)
    print('  GÖLGE TURNUVASI — Çevrimiçi Sunucu')
    print('  Yerel adres : http://localhost:%d/' % PORT)
    print('  WebSocket   : ws://localhost:%d/ws' % PORT)
    print('  Klasör      : %s' % ROOT)
    print('  Durdurmak için Ctrl+C')
    print('=' * 62)
    load_wallets()
    load_lig()
    tasks = [asyncio.create_task(f()) for f in (hub_ticker, duel_loop, wallet_ticker)]
    async with server:
        try:
            await server.serve_forever()
        finally:
            for q in tasks:
                q.cancel()
            save_wallets()


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print('\nSunucu kapatıldı.')
