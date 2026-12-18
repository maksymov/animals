from pathlib import Path
import random
import hashlib
import hmac
import json
import asyncio
from sqlalchemy import text
from database import engine
import secrets
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from database import check_database
from redis_store import check_redis
from fastapi import HTTPException

app = FastAPI(title="Animals Backend")

STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# The first multiplayer version keeps the shared room in memory.
# PostgreSQL can be added later without changing the WebSocket message format.
players: dict[str, dict] = {}
connections: dict[str, WebSocket] = {}
rabbit = {"x": 545.0, "y": 240.0}
animals = {}
round_end = 0
stars = []
EVENTS = {"whale":100,"spark":75,"rainbow":50,"rain":150}
event = {"kind":"","until":0,"coins":[],"duration":30}
next_free_rain = time.monotonic()+5*3600
forest_coins = [dict(x=random.randint(60,1380),y=random.randint(260,900)) for _ in range(8)]
HOMES = {"flat":100,"house":250,"villa":500}
PRICES = {"bow":10,"scarf":15,"hat":20,"crown":50}

rides = {}
ride_offers = {}
def tick():
    global round_end, stars, next_free_rain
    now = time.monotonic()
    for pid,(carrier,end) in list(rides.items()):
        a,b=players.get(pid),players.get(carrier)
        if not a or not b or now>=end or a["arena"] or b["arena"] or a["home"] or b["home"] or b["kind"]!="hedgehog":
            rides.pop(pid,None)
        else: a.update(x=b["x"],y=b["y"]-12)
    for pid,(carrier,end) in list(ride_offers.items()):
        if now>=end or carrier not in players or pid not in players: ride_offers.pop(pid,None)
    if now >= next_free_rain and len(players)==1 and event["until"]<=now and not any(p.get("arena") or p.get("home") for p in players.values()):
        event.update(kind="rain",until=now+25,duration=25,coins=[dict(x=random.randint(50,1390),y=random.randint(50,910)) for _ in range(100)])
        next_free_rain=now+5*3600
    entrants = [p for p in players.values() if p.get('arena')]
    if round_end and (now >= round_end or not entrants):
        best = max((p['stars'] for p in entrants), default=0)
        for p in entrants:
            won = best > 0 and p['stars'] == best
            p['coins'] += 50 if won else 0
            p.update(arena=False,x=580.,y=300.,notice='Победа! +50 лесиков' if won else 'Раунд окончен')
        round_end = 0
        stars = []
    elif not round_end and len(entrants)>=2:
        round_end = now+60
        stars = [dict(x=random.randint(60,660),y=random.randint(65,420)) for _ in range(20)]
        for p in entrants: p['stars']=0

RABBIT_SPOTS = [(540, 100), (560, 365), (350, 140), (150, 340), (610, 245), (380, 365)]
WORLD_WIDTH = 1440
WORLD_HEIGHT = 960
PLAYER_SPEED = 190.0
BANANA_TREES = [(850, 180), (1200, 350), (450, 700), (1050, 760)]


account_ids = {}
saved = {}
auth_attempts = {}
auth_lock = asyncio.Lock()
fields = ("coins","score","kind","owned","outfit","homes","avatar","created_at","display_name")
def progress(p):
    return json.dumps({k:p.get(k,"rabbit") if k=="avatar" else p.get(k,0) if k=="created_at" else p.get(k,"") if k=="display_name" else p[k] for k in fields},sort_keys=True)
@app.on_event("startup")
async def init_accounts():
    if engine:
        async with engine.begin() as c:
            await c.execute(text("CREATE TABLE IF NOT EXISTS game_accounts (nick VARCHAR(32) PRIMARY KEY, salt VARCHAR(64) NOT NULL, password_hash VARCHAR(128) NOT NULL, progress TEXT NOT NULL)"))
            await c.execute(text("CREATE TABLE IF NOT EXISTS game_flats (number INTEGER PRIMARY KEY, nick VARCHAR(32) UNIQUE NOT NULL)"))
async def save_accounts():
    if not engine: return
    async with auth_lock:
        for pid,nick in list(account_ids.items()):
            if pid not in players: continue
            value=progress(players[pid])
            if saved.get(pid)==value: continue
            async with engine.begin() as c:
                await c.execute(text("UPDATE game_accounts SET progress=:p WHERE nick=:n"),{"p":value,"n":nick})
            saved[pid]=value
async def authenticate(pid,msg):
    p=players[pid]
    nick=msg.get("nick","")
    pw=msg.get("password","")
    if not engine or not isinstance(nick,str) or not isinstance(pw,str) or not 3<=len(nick)<=24 or not all(c.isalnum() or c in "_-" for c in nick) or not 8<=len(pw)<=128:
        p["account_notice"]="Ник 3–24 символа, пароль от 8 символов; нужна доступная база."
        return
    nick=nick.lower()
    now=time.monotonic()
    if now-auth_attempts.get(pid,-100)<3:
        p["account_notice"]="Подожди 3 секунды"
        return
    auth_attempts[pid]=now
    async with auth_lock:
        if pid in account_ids or nick in account_ids.values():
            p["account_notice"]="Аккаунт уже используется"
            return
        async with engine.begin() as c:
            row=(await c.execute(text("SELECT salt,password_hash,progress FROM game_accounts WHERE nick=:n"),{"n":nick})).first()
            if msg["type"]=="register":
                if row:
                    p["account_notice"]="Ник занят"
                    return
                p["created_at"]=int(time.time())
                salt=secrets.token_hex(16)
                digest=await asyncio.to_thread(lambda:hashlib.scrypt(pw.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex())
                await c.execute(text("INSERT INTO game_accounts VALUES (:n,:s,:h,:p)"),{"n":nick,"s":salt,"h":digest,"p":progress(p)})
            else:
                salt=row[0] if row else "00"*16
                digest=await asyncio.to_thread(lambda:hashlib.scrypt(pw.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex())
                if not row or not hmac.compare_digest(digest,row[1]):
                    p["account_notice"]="Неверный ник или пароль"
                    return
                p.update(json.loads(row[2]))
                if not p.get("created_at"):
                    p["created_at"]=int(time.time())
                    await c.execute(text("UPDATE game_accounts SET progress=:p WHERE nick=:n"),{"p":progress(p),"n":nick})
        account_ids[pid]=nick
        saved[pid]=progress(p)
        if "flat" in p["homes"]:
            async with engine.begin() as c:
                await c.execute(text("INSERT INTO game_flats (number,nick) SELECT n,:nick FROM generate_series(1,9999) n WHERE NOT EXISTS (SELECT 1 FROM game_flats WHERE number=n) ORDER BY n LIMIT 1 ON CONFLICT DO NOTHING"),{"nick":nick})
                p["flat_number"]=(await c.execute(text("SELECT number FROM game_flats WHERE nick=:nick"),{"nick":nick})).scalar()
        p["nick"]=nick
        p["account_notice"]="Аккаунт подключён"
tag_cooldown=0.0
chat_messages=[]
CHAT_PHRASES=("Привет!","Пока!","Спасибо!","Пойдём к пруду?","Кто на арену?","Поиграем вместе?","Как красиво!","Ура!","Добро пожаловать!","Хорошей игры!")
ufo={"x":random.randint(100,1300),"y":random.randint(300,850),"until":time.monotonic()+600}
def game_state() -> dict:
    if time.monotonic()>ufo["until"]:
        ufo.update(x=random.randint(100,1300),y=random.randint(300,850),until=time.monotonic()+600)

    return {
        "type": "state",
        "chat": chat_messages[-30:],
        "ufo": {"x":ufo["x"],"y":ufo["y"]},
        "event": {**event,"left":max(0,event["until"]-time.monotonic())},
        "forest_coins": forest_coins,
        "round_left": max(0,round_end-time.monotonic()), "stars": stars,
        "players": [{**player, "mushroom_left": max(0,player.get("mushroom_until",0)-time.monotonic()), "carrot_left": max(0,player.get("carrot_until",0)-time.monotonic()) if player["kind"]=="rabbit" else 0, "carrot_wait": max(0,player.get("carrot_ready",0)-time.monotonic()), "honey_left": max(0,player.get("honey_until",0)-time.monotonic()) if player["kind"]=="bear" else 0, "honey_wait": max(0,player.get("honey_ready",0)-time.monotonic()), "fish_wait": max(0,player.get("fish_ready",0)-time.monotonic()), "ride_offer": player["id"] in ride_offers, "riding": player["id"] in rides, "apple_ready": player.get("apple_power",0)>time.monotonic(), "invisible_left": max(0,player.get("invisible_until",0)-time.monotonic()), "food_speed_left": max(0,player.get("food_speed_until",0)-time.monotonic()), "boost_left": max(0, player.get("boost_until", 0) - time.monotonic())} for player in players.values()],
        "rabbit": dict(rabbit),
        "animals": {kind: dict(animal) for kind, animal in animals.items()},
    }


async def broadcast_state() -> None:
    await save_accounts()
    message = game_state()
    disconnected = []
    for player_id, socket in list(connections.items()):
        try:
            await socket.send_json(message)
        except Exception:
            disconnected.append(player_id)
    for player_id in disconnected:
        connections.pop(player_id, None)
        players.pop(player_id, None)
        account_ids.pop(player_id,None)
        saved.pop(player_id,None)
        auth_attempts.pop(player_id,None)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "animals-backend"}


@app.get("/health/database")
async def database_health():
    try:
        status = await check_database()
    except Exception:
        raise HTTPException(status_code=503, detail="Database unavailable")
    if status != "ok":
        raise HTTPException(status_code=503, detail=status)
    return {"status": status}


@app.get("/health/redis")
async def redis_health():
    try:
        status = await check_redis()
    except Exception:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    if status != "ok":
        raise HTTPException(status_code=503, detail=status)
    return {"status": status}


@app.get("/")
async def root():
    return FileResponse(STATIC_DIR / "index.html")


@app.websocket("/ws/game")
async def game_websocket(websocket: WebSocket):
    await websocket.accept()
    player_id = secrets.token_urlsafe(8)
    players[player_id] = {
        "id": player_id,
        "x": float(random.randint(90, 180)),
        "y": float(random.randint(180, 300)),
        "score": 0,
        "kind": "rabbit",
        "avatar": "rabbit", "homes": [], "home": "", "owned": [], "outfit": "", "shop_notice": "",
        "arena": False, "coins": 0, "stars": 0, "notice": "",
    }
    connections[player_id] = websocket
    last_update = time.monotonic()

    await websocket.send_json({**game_state(), "type": "welcome", "player_id": player_id})
    await broadcast_state()

    try:
        while True:
            message = await websocket.receive_json()
            if not isinstance(message, dict):
                continue

            player = players.get(player_id)
            if player is None:
                break

            tick()
            message_type = message.get("type")
            if message_type=="space_exit" and player.get("space"):
                player.update(space=False,x=float(ufo["x"]),y=float(ufo["y"]))
                await broadcast_state()
                continue
            if player.get("space"):
                if message_type=="move":
                    try:
                        dx=max(-1,min(1,float(message.get("x",0))))
                        dy=max(-1,min(1,float(message.get("y",0))))
                    except (ValueError,TypeError):
                        continue
                    now=time.monotonic()
                    dt=min(max(now-last_update,0),0.1)
                    last_update=now
                    mag=max(1,(dx*dx+dy*dy)**0.5)
                    player["x"]=max(25,min(695,player["x"]+dx/mag*PLAYER_SPEED*dt))
                    player["y"]=max(35,min(455,player["y"]+dy/mag*PLAYER_SPEED*dt))
                    for c in player["space_coins"][:]:
                        if (player["x"]-c["x"])**2+(player["y"]-c["y"])**2<28**2:
                            player["space_coins"].remove(c)
                            player["coins"]+=1
                    await broadcast_state()
                continue
            if message_type=="act" and not player["arena"] and not player["home"] and (player["x"]-ufo["x"])**2+(player["y"]-ufo["y"])**2<65**2:
                if player.get("space_visit")!=ufo["until"]:
                    player["space_visit"]=ufo["until"]
                    player["space_coins"]=[dict(x=random.randint(45,675),y=random.randint(45,350)) for _ in range(15)]
                player.update(space=True,x=360.,y=420.)
                await broadcast_state()
                continue
            if message_type in ("tag_join","tag_leave","tag_catch"):
                global tag_cooldown
                eligible=lambda q: not q["arena"] and not q["home"] and not q.get("space")
                if message_type=="tag_leave":
                    player["tag_joined"]=False
                    player["tag_it"]=False
                elif message_type=="tag_join" and eligible(player):
                    player["tag_joined"]=True
                group=[q for q in players.values() if q.get("tag_joined") and eligible(q)]
                if group and not any(q.get("tag_it") for q in group):
                    group[0]["tag_it"]=True
                if message_type=="tag_catch" and player in group and player.get("tag_it") and time.monotonic()>=tag_cooldown:
                    targets=[q for q in group if q is not player and not q.get("invisible_until",0)>time.monotonic() and (q["x"]-player["x"])**2+(q["y"]-player["y"])**2<45**2]
                    if targets:
                        for q in players.values(): q["tag_it"]=False
                        min(targets,key=lambda q:(q["x"]-player["x"])**2+(q["y"]-player["y"])**2)["tag_it"]=True
                        tag_cooldown=time.monotonic()+3
                await broadcast_state()
                continue
            if message_type=="chat":
                phrase=message.get("phrase")
                now=time.monotonic()
                if isinstance(phrase,str) and phrase in CHAT_PHRASES and now-player.get("chat_last",-100)>2:
                    player["chat_last"]=now
                    chat_messages.append({"phrase":phrase,"avatar":player.get("avatar",player["kind"]),"kind":player["kind"]})
                    del chat_messages[:-30]
                    await broadcast_state()
                continue
            if message_type in ("ride_accept","ride_decline"):
                offer=ride_offers.pop(player_id,None)
                if offer and message_type=="ride_accept":
                    carrier,end=offer
                    a=players.get(carrier)
                    if a and end>time.monotonic() and a["kind"]=="hedgehog" and a.get("apple_power",0)>time.monotonic() and not any(q["arena"] or q["home"] for q in (a,player)) and (a["x"]-player["x"])**2+(a["y"]-player["y"])**2<80**2 and carrier not in rides and player_id not in rides and not any(c in (carrier,player_id) for c,e in rides.values()):
                        rides[player_id]=(carrier,time.monotonic()+5)
                        a["apple_power"]=0
                        a["apple_cooldown"]=time.monotonic()+30
                await broadcast_state()
                continue
            if player_id in rides:
                last_update=time.monotonic()
                await broadcast_state()
                continue
            if message_type == "food":
                item=message.get("item")
                if item in ("banana","berry") and not player["arena"] and not player["home"] and (player["x"]-350)**2+(player["y"]-650)**2<100**2:
                    price=5 if item=="banana" else 10
                    if player["coins"]>=price:
                        player["coins"]-=price
                        player["food_speed_until" if item=="banana" else "invisible_until"]=time.monotonic()+(15 if item=="banana" else 20)
                        player["shop_notice"]="Способность активирована!"
                    else: player["shop_notice"]="Не хватает лесиков"
                await broadcast_state()
                continue
            if message_type == "display_name":
                name=message.get("name")
                if player_id in account_ids and isinstance(name,str):
                    name=name.strip()
                    if 1<=len(name)<=20 and all(ch.isalpha() or ch in " -_" for ch in name):
                        player["display_name"]=name
                        player["account_notice"]="Имя зверюшки сохранено"
                    else:
                        player["account_notice"]="Имя: 1–20 букв, без личных данных"
                await broadcast_state()
                continue
            if message_type == "avatar":
                item=message.get("item")
                if player_id in account_ids and isinstance(item,str) and item in ("rabbit","bear","hedgehog","squirrel","cat","monkey","bird","donkey"):
                    player["avatar"]=item
                await broadcast_state()
                continue
            if message_type in ("register","login"):
                try:
                    await authenticate(player_id,message)
                except Exception:
                    player["account_notice"]="Ошибка базы данных"
                await broadcast_state()
                continue
            if message_type=="flat_dial":
                player["flat_notice"]="Нужен аккаунт"
                n=message.get("number")
                if engine and player_id in account_ids and type(n) is int and 1<=n<=9999 and not player["arena"] and not player["home"] and (player["x"]-1045)**2+(player["y"]-140)**2<90**2:
                    nick=account_ids[player_id]
                    async with auth_lock:
                        async with engine.begin() as c:
                            owner=(await c.execute(text("SELECT nick FROM game_flats WHERE number=:n"),{"n":n})).scalar()
                            if owner==nick:
                                player["home"]="flat"
                                player["flat_notice"]="Твоя квартира"
                            elif owner:
                                player["flat_notice"]="Квартира занята"
                            elif "flat" in player["homes"]:
                                player["flat_notice"]="У тебя уже есть квартира"
                            elif player["coins"]<100:
                                player["flat_notice"]="Не хватает лесиков"
                            else:
                                result=await c.execute(text("INSERT INTO game_flats VALUES (:n,:nick) ON CONFLICT DO NOTHING RETURNING number"),{"n":n,"nick":nick})
                                if result.scalar():
                                    player["coins"]-=100
                                    player["homes"].append("flat")
                                    player["flat_number"]=n
                                    player["home"]="flat"
                                    player["flat_notice"]="Квартира куплена!"
                                else:
                                    player["flat_notice"]="Номер занят"
                await broadcast_state()
                continue
            if message_type in ("home_buy","home_enter","home_exit"):
                item = message.get("item")
                if message_type == "home_exit":
                    player["home"]=""
                elif isinstance(item,str) and item in HOMES:
                    if message_type == "home_buy" and item=="flat":
                        player["shop_notice"]="Выбери номер у домофона"
                    elif message_type == "home_buy" and item not in player["homes"]:
                        if player["coins"] >= HOMES[item]:
                            player["coins"]-=HOMES[item]
                            player["homes"].append(item)
                            player["shop_notice"]="Жильё куплено!"
                        else:
                            player["shop_notice"]="Не хватает лесиков"
                    elif message_type == "home_enter" and item in player["homes"] and not player["arena"]:
                        player["home"]=item
                await broadcast_state()
                continue
            if player["home"] and message_type in ("move","act"):
                last_update=time.monotonic()
                continue
            if message_type == "event":
                item = message.get("item")
                if isinstance(item,str) and item in EVENTS:
                    if event["until"] > time.monotonic():
                        player["shop_notice"]="Другой ивент уже идёт"
                    elif player["coins"] < EVENTS[item]:
                        player["shop_notice"]="Не хватает лесиков"
                    else:
                        player["coins"]-=EVENTS[item]
                        event.update(kind=item,until=time.monotonic()+30,duration=30,coins=[dict(x=random.randint(50,1390),y=random.randint(50,910)) for _ in range(100)] if item=="rain" else [])
                        player["shop_notice"]="Ивент запущен!"
                await broadcast_state()
                continue
            if message_type in ("buy", "equip"):
                item = message.get("item")
                if isinstance(item, str) and item in PRICES:
                    if message_type == "buy" and item not in player["owned"]:
                        if player["coins"] >= PRICES[item]:
                            player["coins"] -= PRICES[item]
                            player["owned"].append(item)
                            player["shop_notice"] = "Куплено!"
                        else:
                            player["shop_notice"] = "Не хватает лесиков"
                    if item in player["owned"]:
                        player["outfit"] = item
                        player["shop_notice"] = "Наряд надет!"
                elif message_type == "equip" and item == "":
                    player["outfit"] = ""
                    player["shop_notice"] = "Наряд снят"
                await broadcast_state()
                continue
            if message_type == "leave":
                player.update(arena=False,x=580.,y=300.)
                await broadcast_state()
                continue
            if message_type == "choose":
                kind = message.get("kind")
                if kind in ("rabbit", "bear", "hedgehog", "squirrel", "monkey", "bird", "donkey", "cat"):
                    player["kind"] = kind
                    player["boost_until"] = 0
                    await broadcast_state()
            elif message_type == "move":
                try:
                    move_x = max(-1.0, min(1.0, float(message.get("x", 0))))
                    move_y = max(-1.0, min(1.0, float(message.get("y", 0))))
                except (TypeError, ValueError):
                    continue

                magnitude = (move_x * move_x + move_y * move_y) ** 0.5
                if magnitude > 1:
                    move_x /= magnitude
                    move_y /= magnitude

                now = time.monotonic()
                delta = min(max(now - last_update, 0.0), 0.1)
                last_update = now
                speed = PLAYER_SPEED * (2 if player.get("boost_until", 0) > now and player["kind"] == "monkey" or (not player["arena"] and player.get("food_speed_until",0)>now) else 1)
                if player["kind"]=="rabbit" and not player["arena"] and not player["home"] and player.get("carrot_until",0)>now:
                    speed=PLAYER_SPEED*2.5
                if not player["arena"] and player.get("mushroom_until",0)>now:
                    speed=PLAYER_SPEED*0.2
                player["x"] = max(35.0, min((720 if player["arena"] else WORLD_WIDTH) - 35.0, player["x"] + move_x * speed * delta))
                player["y"] = max(42.0, min((480 if player["arena"] else WORLD_HEIGHT) - 35.0, player["y"] + move_y * speed * delta))
                if not player["arena"] and not player["home"]:
                    for coin in forest_coins[:]:
                        if (player["x"]-coin["x"])**2+(player["y"]-coin["y"])**2<(150 if player["kind"]=="bear" and player.get("honey_until",0)>now else 28)**2:
                            forest_coins.remove(coin)
                            player["coins"]+=1
                            forest_coins.append(dict(x=random.randint(60,1380),y=random.randint(260,900)))
                if not player["arena"] and event["kind"]=="rain" and event["until"]>now:
                    for coin in event["coins"][:]:
                        if (player["x"]-coin["x"])**2+(player["y"]-coin["y"])**2<(150 if player["kind"]=="bear" and player.get("honey_until",0)>now else 30)**2:
                            event["coins"].remove(coin)
                            player["coins"]+=1
                await broadcast_state()

            elif message_type == "act":
                if player["arena"]:
                    if round_end:
                        for star in stars[:]:
                            if (player["x"]-star["x"])**2+(player["y"]-star["y"])**2<45**2:
                                stars.remove(star)
                                player["stars"]+=1
                                stars.append(dict(x=random.randint(60,660),y=random.randint(65,420)))
                                break
                    await broadcast_state()
                    continue
                if any((player["x"]-x)**2+(player["y"]-y)**2<45**2 for x,y in [(120,360),(620,620),(1150,780),(920,390),(260,850)]):
                    if player.get("mushroom_until",0)<=time.monotonic():
                        player["mushroom_until"]=time.monotonic()+10
                    await broadcast_state()
                    continue
                if not round_end and (player["x"]-580)**2+(player["y"]-300)**2<70**2:
                    player.update(arena=True,x=float(random.randint(80,200)),y=240.,stars=0,notice="",boost_until=0)
                    tick()
                    await broadcast_state()
                    continue
                if player["kind"]=="rabbit" and not player["home"] and (player["x"]-180)**2+(player["y"]-680)**2<85**2:
                    now=time.monotonic()
                    if now>=player.get("carrot_ready",0):
                        player["carrot_until"]=now+15
                        player["carrot_ready"]=now+30
                    await broadcast_state()
                    continue
                if player["kind"] == "bear" and (player["x"]-255)**2+(player["y"]-75)**2<85**2:
                    now=time.monotonic()
                    if now>=player.get("honey_ready",0):
                        player["honey_until"]=now+10
                        player["honey_ready"]=now+40
                    await broadcast_state()
                    continue
                if player["kind"] == "hedgehog":
                    now=time.monotonic()
                    if player.get("apple_power",0)>now:
                        candidates=[q for q in players.values() if q["id"]!=player_id and not q["arena"] and not q["home"] and q["id"] not in rides and (q["x"]-player["x"])**2+(q["y"]-player["y"])**2<65**2]
                        if candidates:
                            q=min(candidates,key=lambda q:(q["x"]-player["x"])**2+(q["y"]-player["y"])**2)
                            ride_offers[q["id"]]=(player_id,now+10)
                            await broadcast_state()
                            continue
                    if now>=player.get("apple_cooldown",0) and any((player["x"]-x)**2+(player["y"]-y)**2<75**2 for x,y in [(100,100),(650,100),(400,415),(800,450),(700,800)]):
                        player["apple_power"]=now+120
                        await broadcast_state()
                        continue
                if player["kind"] == "cat" and (player["x"]-450)**2+(player["y"]-340)**2<125**2:
                    now=time.monotonic()
                    if player.get("fish_ready",0)<=now:
                        player["fish_ready"]=now+40
                        player["invisible_until"]=now+20
                        player["notice"]="Рыбка поймана! Невидимость 20 сек."
                    await broadcast_state()
                    continue
                if player["kind"] == "cat" and (player["x"]-450)**2+(player["y"]-340)**2<115**2:
                    now=time.monotonic()
                    if now>=player.get("fish_ready",0):
                        player["invisible_until"]=now+20
                        player["fish_ready"]=now+40
                    await broadcast_state()
                    continue
                if player["kind"] == "monkey" and any((player["x"]-x)**2 + (player["y"]-y)**2 < 75**2 for x,y in BANANA_TREES):
                    if player.get("boost_until", 0) <= time.monotonic():
                        player["boost_until"] = time.monotonic() + 5
                    await broadcast_state()
                    continue
                target = min([rabbit, *animals.values()], key=lambda a: (player["x"] - a["x"]) ** 2 + (player["y"] - a["y"]) ** 2)
                distance = ((player["x"] - target["x"]) ** 2 + (player["y"] - target["y"]) ** 2) ** 0.5
                if distance < 68:
                    player["score"] += 1
                    target["x"], target["y"] = random.choice(RABBIT_SPOTS)
                await broadcast_state()

    except WebSocketDisconnect:
        pass
    finally:
        await save_accounts()
        account_ids.pop(player_id,None)
        saved.pop(player_id,None)
        auth_attempts.pop(player_id,None)
        connections.pop(player_id, None)
        players.pop(player_id, None)
        await broadcast_state()
