from pathlib import Path
import random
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
RABBIT_SPOTS = [(540, 100), (560, 365), (350, 140), (150, 340), (610, 245), (380, 365)]
WORLD_WIDTH = 1440
WORLD_HEIGHT = 960
PLAYER_SPEED = 190.0
BANANA_TREES = [(850, 180), (1200, 350), (450, 700), (1050, 760)]


def game_state() -> dict:
    return {
        "type": "state",
        "players": [{**player, "boost_left": max(0, player.get("boost_until", 0) - time.monotonic())} for player in players.values()],
        "rabbit": dict(rabbit),
        "animals": {kind: dict(animal) for kind, animal in animals.items()},
    }


async def broadcast_state() -> None:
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

            message_type = message.get("type")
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
                speed = PLAYER_SPEED * (2 if player.get("boost_until", 0) > now and player["kind"] == "monkey" else 1)
                player["x"] = max(35.0, min(WORLD_WIDTH - 35.0, player["x"] + move_x * speed * delta))
                player["y"] = max(42.0, min(WORLD_HEIGHT - 35.0, player["y"] + move_y * speed * delta))
                await broadcast_state()

            elif message_type == "act":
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
        connections.pop(player_id, None)
        players.pop(player_id, None)
        await broadcast_state()
