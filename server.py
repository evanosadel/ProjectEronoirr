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
HARITA_SAYI = 8            # 0-7 arena haritaları; 8 = rastgele (oyundaki menüyle aynı numaralar)
MODLAR = {'takim': MAX_PLAYERS, 'teke': 2}   # oda türü -> en çok oyuncu; 'teke' 10 turluk 1v1
MODLAR.update(test=6, kolezyum=2)
SECIM_HARITA, SECIM_KAHRAMAN, SECIM_HAZIR = [float(x) for x in os.environ.get('GOLGE_SECIM', '14,20,4').split(',')]
KOLEZYUM_SURE, KOLEZYUM_HEDEF = 180, 2
TUR_SAYI = 10
TUR_PUAN = {10: 3}         # son tur 3 puan, ötekiler 1
# 1v1 süreleri: hazırlık, geri sayım, dövüş, tur arası (saniye)
TEKE_DUKKAN, TEKE_SAYIM, TEKE_DOVUS, TEKE_ARA = [float(x) for x in os.environ.get('GOLGE_TEKE', '30,2.2,80,2.6').split(',')]
HUB_BOUNDS = (-190.0, 51.0, -84.0, 54.0)

mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('image/png', '.png')
mimetypes.add_type('image/jpeg', '.jpg')
mimetypes.add_type('image/svg+xml', '.svg')
mimetypes.add_type('audio/wav', '.wav')
mimetypes.add_type('audio/mpeg', '.mp3')
mimetypes.add_type('text/css', '.css')


class Client:
    __slots__ = ('id', 'ws', 'name', 'hero', 'room', 'x', 'z', 'hello', 'closed', 'wid', 'look', 'emo_t', 'own_duel', 'lig_t', 'meydan')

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
        self.meydan = None   # (kime, ne zaman) kolezyum düellosu daveti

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
    return {'code': room['code'], 'host': room['host'], 'state': room['state'], 'players': room_players(room),
            'mod': room['mod'], 'harita': oda_haritasi(room), 'oy': room['oy'], 'enCok': MODLAR[room['mod']]}


def oda_haritasi(room, kura=False):
    """En çok oy alan harita. Eşitlikte lobide şimdiki seçim durur; seçim ekranı bitince kura çekilir."""
    say = {}
    for v in room['oy'].values():
        say[v] = say.get(v, 0) + 1
    if say:
        en = max(say.values())
        ust = sorted(h for h, n in say.items() if n == en)
        room['harita'] = rng.choice(ust) if kura else room['harita'] if room['harita'] in ust else ust[0]
    return room['harita']


def harita_no(v, yoksa=0):
    return v if type(v) is int and 0 <= v <= HARITA_SAYI else yoksa


def hazir_olmayan(room):
    """Oda sahibi başlatarak hazır olduğunu söylemiş olur; ötekilerin hepsi hazır olmalı."""
    return [p for p in room_players(room) if p['id'] != room['host'] and not p['ready']]


def rooms_public():
    out = []
    for r in rooms.values():
        if r['mod'] == 'kolezyum':
            continue
        ps = room_players(r)
        out.append({'code': r['code'], 'state': 'lobby' if r['state'] == 'lobby' else 'play', 'mod': r['mod'], 'enCok': MODLAR[r['mod']], 'count': len(ps), 'names': [p['name'] for p in ps]})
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
    oda_haritasi(room)      # sahip ayrılıyorsa seçtiği harita kalsın
    room['oy'].pop(c.id, None)
    if c.id in room['order']:
        room['order'].remove(c.id)
    if not room['players']:
        rooms.pop(room['code'], None)
    else:
        if room['host'] == c.id:
            room['host'] = room['order'][0]
        if len(room['players']) == 1 and room['mod'] != 'test' and room['state'] != 'secim':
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
           'cikan': {}, 'mod': room['mod'],
           'sure': {'test': 3600, 'kolezyum': KOLEZYUM_SURE}.get(room['mod'], MATCH_TIME), 'hedef': {'test': 9999, 'kolezyum': KOLEZYUM_HEDEF}.get(room['mod'], MATCH_TARGET), 't0': time.monotonic(), 'son': None,
           # aynı tarayıcının iki sekmesi birbirine puan kazandıramaz
           'puan': room['mod'] in ('takim', 'teke') and None not in wid and len(set(wid)) == len(ps)}
    maclar[mac['id']] = mac
    while len(maclar) > MAC_SAKLA:
        maclar.pop(next(iter(maclar)))
    room['mac'] = mac
    mac['saat'] = asyncio.create_task(teke_akisi(mac) if mac['mod'] == 'teke' else mac_saati(mac))
    return mac


def mac_kalan(mac):
    return {i for i in mac['team'] if i not in mac['cikan']}


async def mac_saati(mac):
    await asyncio.sleep(mac['sure'])
    k = [sum(v[0] for i, v in mac['sayi'].items() if mac['team'][i] == t) for t in (0, 1)]
    await mac_bitir(mac, -1 if k[0] == k[1] else 0 if k[0] > k[1] else 1, 'sure')


async def mac_bitir(mac, kazanan, neden):
    if mac['son']:
        return
    sayilir = mac['puan'] and neden != 'hata' and (neden != 'ayrildi' or time.monotonic() - mac['t0'] >= MATCH_VOID)
    mac['son'] = {'t': 'macson', 'id': mac['id'], 'kazanan': kazanan, 'neden': neden, 'sayi': mac['sayi'], 'puan': sayilir}
    if mac['saat'] is not asyncio.current_task():
        mac['saat'].cancel()
    await broadcast(mac['son'], only=mac_kalan(mac))
    await kolez_bitir(mac, kazanan)


async def mac_oldu(mac, olen, by, tn=None):
    if mac['son'] or olen not in mac_kalan(mac):
        return
    if mac['mod'] == 'teke':
        if mac.get('faz') == 'dovus' and tn == mac['tur'] and olen not in mac['olen']:
            mac['olen'].append(olen)
            mac['sayi'][olen][1] += 1
            mac['olay'].set()
        return
    mac['sayi'][olen][1] += 1
    sayildi = isinstance(by, str) and by in mac['team'] and mac['team'][by] != mac['team'][olen]
    if sayildi:
        mac['sayi'][by][0] += 1
    await broadcast({'t': 'skor', 'id': mac['id'], 'sayi': mac['sayi'], 'by': by if sayildi else None, 'olen': olen,
                     'kalan': round(mac['sure'] - (time.monotonic() - mac['t0']), 1)}, only=mac_kalan(mac))
    if sayildi and mac['sayi'][by][0] >= mac['hedef']:
        await mac_bitir(mac, mac['team'][by], 'hedef')


# ---------- 10 turluk 1v1: hazırlık -> dövüş -> sonuç; turu ve maçı kimin kazandığını sunucu söyler ----------
async def teke_yay(mac, faz, **ek):
    mac['faz'] = faz
    await broadcast(dict({'t': 'tur', 'id': mac['id'], 'faz': faz, 'no': mac['tur'], 'sayi': mac['sayi']}, **ek), only=mac_kalan(mac))


async def teke_bekle(mac, sure):
    try:
        await asyncio.wait_for(mac['olay'].wait(), sure)
    except asyncio.TimeoutError:
        pass


async def teke_akisi(mac):
    try:
        a, b = mac['team']
        for no in range(1, TUR_SAYI + 1):
            mac.update(tur=no, hazir=set(), olay=asyncio.Event())
            await teke_yay(mac, 'dukkan', kalan=TEKE_DUKKAN)
            await teke_bekle(mac, TEKE_DUKKAN)
            mac.update(olen=[], can={}, olay=asyncio.Event())
            await teke_yay(mac, 'dovus', sayim=TEKE_SAYIM, kalan=TEKE_DOVUS)
            await teke_bekle(mac, TEKE_SAYIM + TEKE_DOVUS)
            if mac['olen']:
                await asyncio.sleep(.4)     # aynı anda düşenler berabere sayılsın
                neden, kazanan = 'olum', None if len(mac['olen']) > 1 else b if a in mac['olen'] else a
            else:
                ca, cb = mac['can'].get(a, 1.0), mac['can'].get(b, 1.0)
                neden, kazanan = 'sure', None if abs(ca - cb) < .01 else a if ca > cb else b
            if kazanan:
                mac['sayi'][kazanan][0] += TUR_PUAN.get(no, 1)
            await teke_yay(mac, 'bitti', kazanan=kazanan, neden=neden)
            await asyncio.sleep(TEKE_ARA)
        k = mac['sayi'][a][0] - mac['sayi'][b][0]
        await mac_bitir(mac, -1 if k == 0 else mac['team'][a if k > 0 else b], 'tur')
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print('[hata] 1v1 akışı', repr(e))
        await mac_bitir(mac, -1, 'hata')


async def teke_hazir(mac, cid):
    if not mac or mac['son'] or mac.get('faz') != 'dukkan' or cid not in mac_kalan(mac):
        return
    mac['hazir'].add(cid)
    await broadcast({'t': 'turhazir', 'id': mac['id'], 'kim': sorted(mac['hazir'])}, only=mac_kalan(mac))
    if mac['hazir'] >= mac_kalan(mac):
        mac['olay'].set()


# ---------- seçim ekranı: harita oylaması -> sırayla kahraman -> karşılaşma ----------
async def secim_yay(room, sure=None):
    S = room['secim']
    if sure is not None:
        S['bit'] = time.monotonic() + sure
    ps = room['players']
    sira = [{'id': i, 'team': ps[i]['team'], 'name': ps[i]['name'], 'hero': S['kilit'].get(i) or S['gecici'].get(i), 'kilit': i in S['kilit']} for i in S['sira'] if i in ps]
    no = next((n for n, p in enumerate(sira) if not p['kilit']), len(sira)) if S['faz'] == 'kahraman' else 0
    await broadcast({'t': 'secim', 'faz': S['faz'], 'kalan': round(max(0, S['bit'] - time.monotonic()), 1), 'no': no, 'sira': sira,
                     'oy': room['oy'], 'harita': S.get('harita', -1)}, only=set(ps))


async def secim_bekle(S, sure):
    S['olay'].clear()
    try:
        await asyncio.wait_for(S['olay'].wait(), sure)
    except asyncio.TimeoutError:
        pass


def secim_bitti_mi(room):
    return room['state'] != 'secim' or rooms.get(room['code']) is not room or not room['players'] or (len(room['players']) < 2 and room['mod'] != 'test')


async def secim_akisi(room):
    try:
        a = [i for i in room['order'] if i in room['players'] and room['players'][i]['team'] == 0]
        b = [i for i in room['order'] if i in room['players'] and room['players'][i]['team'] == 1]
        if rng.random() < .5:
            a, b = b, a
        sira = [i for k in range(max(len(a), len(b))) for g in (a, b) for i in g[k:k + 1]]
        S = room['secim'] = {'faz': 'harita', 'sira': sira, 'no': 0, 'kilit': {}, 'gecici': {}, 'oyveren': set(), 'olay': asyncio.Event(), 'bit': 0}
        await secim_yay(room, SECIM_HARITA)
        await secim_bekle(S, SECIM_HARITA)
        if secim_bitti_mi(room):
            return await secim_iptal(room)
        h = oda_haritasi(room, kura=True)
        S['harita'] = h if h < HARITA_SAYI else rng.randrange(HARITA_SAYI)
        S['faz'] = 'kahraman'
        for no, cid in enumerate(sira):
            S['no'] = no
            if cid not in room['players']:
                continue
            await secim_yay(room, SECIM_KAHRAMAN)
            bit = time.monotonic() + SECIM_KAHRAMAN
            while cid in room['players'] and cid not in S['kilit'] and time.monotonic() < bit and not secim_bitti_mi(room):
                await secim_bekle(S, bit - time.monotonic())
            if secim_bitti_mi(room):
                return await secim_iptal(room)
            if cid not in room['players']:
                continue
            if cid not in S['kilit']:
                alan = set(S['kilit'].values())
                aday = [S['gecici'].get(cid), room['players'][cid]['hero']] + rng.sample(sorted(HEROES), len(HEROES))
                S['kilit'][cid] = next(x for x in aday if x and x not in alan)
            room['players'][cid]['hero'] = S['kilit'][cid]
            if cid in clients:
                clients[cid].hero = S['kilit'][cid]
        S['faz'] = 'hazir'
        S['no'] = len(sira)
        await secim_yay(room, SECIM_HAZIR)
        S['olay'].clear()
        await secim_bekle(S, SECIM_HAZIR)
        if secim_bitti_mi(room):
            return await secim_iptal(room)
        await maci_baslat(room, S['harita'])
    except asyncio.CancelledError:
        raise
    except Exception as e:
        print('[hata] seçim', repr(e))
        await secim_iptal(room)


async def secim_iptal(room):
    room.pop('secim', None)
    if room['state'] == 'secim':
        room['state'] = 'lobby'
    for p in room['players'].values():
        p['ready'] = False
    if room['players']:
        await broadcast({'t': 'secimbitti', 'neden': 'Oyuncu ayrıldı, yeniden hazır verin.'}, only=set(room['players']))
        await broadcast_room(room)
    await broadcast_rooms()


async def maci_baslat(room, harita):
    room.pop('secim', None)
    for p in room['players'].values():
        p['ready'] = False
    room['state'] = 'play'
    ps = room_players(room)
    mac = mac_basla(room)
    await broadcast({'t': 'start', 'mod': room['mod'], 'harita': harita, 'tur': TUR_SAYI, 'target': mac['hedef'], 'time': mac['sure'], 'players': ps, 'room': room['code'], 'mac': mac['id'], 'puan': mac['puan']}, only=set(room['players'].keys()))
    await broadcast_room(room)
    await broadcast_rooms()


# ---------- kolezyumda gerçek oyuncu düellosu: köydeki herkes izler ----------
kolez = {'oda': None}


def kolez_durum():
    room = kolez['oda']
    if not room:
        return {'t': 'kolezyum', 'acik': False}
    return {'t': 'kolezyum', 'acik': True, 'd': [{'id': p['id'], 'name': p['name'], 'hero': p['hero'], 'team': p['team']} for p in kolez['ps']], 'sayi': room['mac']['sayi'] if room.get('mac') else {}}


async def kolez_baslat(a, b):
    code = new_code()
    room = {'code': code, 'host': a.id, 'state': 'lobby', 'mod': 'kolezyum', 'harita': 0, 'oy': {}, 'order': [a.id, b.id],
            'players': {q.id: {'id': q.id, 'name': q.name, 'hero': q.hero, 'team': i, 'ready': True} for i, q in enumerate((a, b))}}
    rooms[code] = room
    a.room = b.room = code
    kolez['oda'] = room
    kolez['ps'] = [dict(p) for p in room_players(room)]
    await maci_baslat(room, 99)
    await broadcast(kolez_durum())


async def kolez_bitir(mac, kazanan):
    room = kolez['oda']
    if not room or room.get('mac') is not mac:
        return
    kolez['oda'] = None
    ad = next((p['name'] for p in kolez['ps'] if p['team'] == kazanan), None)
    await broadcast({'t': 'kolezyum', 'acik': False, 'kazanan': kazanan, 'ad': ad})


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
    if old and old.get('secim'):
        old['secim']['olay'].set()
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


async def ad_degistir(c, ad):
    """Görünen ad bağlıyken değişti: oda, köy ve liderlik listesi aynı adı göstersin."""
    global hub_dirty
    ad = temiz_ad(ad)
    if not ad or ad == c.name:
        return
    c.name = ad
    hub_dirty = True
    room = rooms.get(c.room)
    if room and c.id in room['players']:
        room['players'][c.id]['name'] = ad
        await broadcast_room(room)
        await broadcast_rooms()
    satir = [lig[k][c.wid] for k in LIG_MOD if c.wid in lig[k]]
    if satir:
        for q in satir:
            q['ad'] = ad
        save_lig()
        for q in list(clients.values()):
            if q.hello:
                await q.send(lig_public(q))


def temiz_ad(v):
    return re.sub(r'[<>&"\']', '', str(v or '')).strip()[:16]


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
        name = temiz_ad(m.get('name')) or ('Gezgin' + c.id[:3].upper())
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
        if kolez['oda']:
            await c.send(kolez_durum())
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
    elif t == 'ad':
        await ad_degistir(c, m.get('name'))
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
        harita = harita_no(m.get('harita'))
        room = {'code': code, 'host': c.id, 'state': 'lobby', 'mod': m['mod'] if m.get('mod') in ('takim', 'teke', 'test') else 'takim',
                'harita': harita, 'oy': {c.id: harita}, 'order': [c.id], 'players': {c.id: {'id': c.id, 'name': c.name, 'hero': hero, 'team': 0, 'ready': False}}}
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
        if room['state'] != 'lobby':
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Bu odada maç sürüyor.'}, ensure_ascii=False))
            return
        if len(room['players']) >= MODLAR[room['mod']]:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Oda dolu (en fazla %d savaşçı).' % MODLAR[room['mod']]}, ensure_ascii=False))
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
        if not room or c.id not in room['players'] or room['state'] != 'lobby':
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
        if not room or c.id not in room['players'] or room['state'] != 'lobby':
            return
        room['players'][c.id]['ready'] = bool(m.get('v'))
        await broadcast_room(room)
    elif t == 'harita':
        room = rooms.get(c.room)
        S = (room or {}).get('secim')
        if not room or c.id not in room['players'] or room['state'] == 'play' or (room['state'] == 'secim' and (not S or S['faz'] != 'harita')):
            return
        room['oy'][c.id] = harita_no(m.get('v'), oda_haritasi(room))
        if room['state'] == 'secim':
            S['oyveren'].add(c.id)
            await secim_yay(room)
            if S['oyveren'] >= set(room['players']):
                S['olay'].set()
            return
        await broadcast_room(room)
    elif t == 'sec':
        room = rooms.get(c.room)
        S = (room or {}).get('secim')
        if not room or room['state'] != 'secim' or not S or S['faz'] != 'kahraman' or S['no'] >= len(S['sira']) or S['sira'][S['no']] != c.id:
            return
        h = m.get('hero')
        if h not in HEROES or h in S['kilit'].values():
            return
        S['gecici'][c.id] = h
        if m.get('kilit'):
            S['kilit'][c.id] = h
            S['olay'].set()
        else:
            await secim_yay(room)
    elif t == 'mod':
        room = rooms.get(c.room)
        if not room or room['host'] != c.id or room['state'] != 'lobby' or m.get('v') not in ('takim', 'teke', 'test') or m['v'] == room['mod']:
            return
        if len(room['players']) > MODLAR[m['v']]:
            await c.send({'t': 'err', 'msg': '1v1 için odada en fazla 2 savaşçı olmalı.'})
            return
        room['mod'] = m['v']
        for p in room['players'].values():      # hazır verenler başka bir maç türüne hazır demişti
            p['ready'] = False
        await broadcast_room(room)
        await broadcast_rooms()
    elif t == 'turhazir':
        await teke_hazir((rooms.get(c.room) or {}).get('mac') if c.room else None, c.id)
    elif t == 'start':
        room = rooms.get(c.room)
        if not room or c.id not in room['players']:
            return
        if room['host'] != c.id:
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Savaşı yalnızca oda sahibi başlatabilir.'}, ensure_ascii=False))
            return
        if len(room['players']) < 2 and room['mod'] != 'test':
            await c.ws.send_text(json.dumps({'t': 'err', 'msg': 'Başlamak için en az 2 savaşçı gerekli.'}, ensure_ascii=False))
            return
        if room['state'] != 'lobby':
            return
        eksik = hazir_olmayan(room)
        if eksik:
            await c.send({'t': 'err', 'msg': 'Hazır olmayan var: ' + ', '.join(p['name'] for p in eksik)})
            return
        ps = room_players(room)
        n0 = sum(1 for p in ps if p['team'] == 0)
        n1 = sum(1 for p in ps if p['team'] == 1)
        if room['mod'] != 'test' and (n0 == 0 or n1 == 0 or abs(n0 - n1) > 1):
            # takımları dengeli dağıt (host mavi başlar)
            order = [room['host']] + [pid for pid in room['order'] if pid != room['host']]
            for i, pid in enumerate(order):
                room['players'][pid]['team'] = i % 2
            await broadcast_room(room)
        room.pop('secim', None)
        for p in room['players'].values():
            p['ready'] = False
        room['state'] = 'play'
        ps = room_players(room)
        harita = oda_haritasi(room)
        if harita >= HARITA_SAYI:
            harita = rng.randrange(HARITA_SAYI)
        mac = mac_basla(room)
        await broadcast({'t': 'start', 'mod': room['mod'], 'harita': harita, 'tur': TUR_SAYI, 'target': mac['hedef'], 'time': mac['sure'], 'players': ps, 'room': room['code'], 'mac': mac['id'], 'puan': mac['puan']}, only=set(room['players'].keys()))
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
    elif t == 'meydan':
        q = clients.get(m.get('to'))
        if not q or q is c or q.room or c.room or kolez['oda']:
            await c.send({'t': 'meydanred', 'neden': 'Kumda başka bir düello var.' if kolez['oda'] else 'Bu gezgin şu an uygun değil.'})
            return
        c.meydan = (q.id, time.monotonic())
        await q.send({'t': 'meydan', 'from': c.id, 'name': c.name, 'hero': c.hero})
    elif t == 'meydanyanit':
        q = clients.get(m.get('to'))
        son = getattr(q, 'meydan', None) if q else None
        if not son or son[0] != c.id or time.monotonic() - son[1] > 40:
            return
        q.meydan = None
        if not m.get('v'):
            await q.send({'t': 'meydanred', 'neden': c.name + ' meydan okumanı geri çevirdi.'})
        elif q.room or c.room or kolez['oda']:
            for z in (q, c):
                await z.send({'t': 'meydanred', 'neden': 'Kum şu an dolu.'})
        else:
            await kolez_baslat(q, c)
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
        if kolez['oda'] is room and isinstance(m.get('d'), dict) and m['d'].get('k') in ('st', 'yap', 'oku'):
            await broadcast({'t': 'kolezde', 'from': c.id, 'd': m['d']}, only={i for i, q in clients.items() if not q.room})
        data = {'t': 'relay', 'from': c.id, 'room': room['code'], 'd': m.get('d')}
        await broadcast(data, only=set(room['players'].keys()), skip={c.id})
        d = m.get('d')
        mac = room.get('mac')
        if not isinstance(d, dict) or not mac:
            return
        if d.get('k') == 'oldum':
            await mac_oldu(mac, c.id, d.get('by'), d.get('tn'))
        elif d.get('k') == 'st' and mac.get('faz') == 'dovus' and d.get('tn') == mac['tur']:
            hp, mhp = d.get('hp'), d.get('mhp')     # süre dolarsa turu canı çok kalan alır
            if type(hp) in (int, float) and type(mhp) in (int, float) and mhp > 0:
                mac['can'][c.id] = max(0.0, min(1.0, hp / mhp))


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
