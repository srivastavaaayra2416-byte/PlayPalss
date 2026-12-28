import os, uuid, random, copy
from datetime import datetime, timezone
from flask import Flask, jsonify, request, send_from_directory
from flask_socketio import SocketIO, join_room, leave_room, emit
from flask_sqlalchemy import SQLAlchemy
from flask_cors import CORS

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "change-this-before-deployment")
db_url = os.getenv("DATABASE_URL", "sqlite:///playpals_dev.db")
for prefix in ("postgres://", "postgresql://"):
    if db_url.startswith(prefix):
        db_url = "postgresql+psycopg://" + db_url[len(prefix):]
app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)
CORS(app, origins=os.getenv("CORS_ORIGINS", "*").split(","))
socketio = SocketIO(app, cors_allowed_origins="*" if os.getenv("CORS_ORIGINS", "*") == "*" else os.getenv("CORS_ORIGINS").split(","))

def uid():
    return str(uuid.uuid4())

class User(db.Model):
    __tablename__ = "users"
    id = db.Column(db.String(36), primary_key=True, default=uid)
    guest_key = db.Column(db.String(80), unique=True, nullable=False, index=True)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    profile = db.relationship("PlayerProfile", backref="user", uselist=False, cascade="all,delete-orphan")
    stats = db.relationship("PlayerStatistics", backref="user", uselist=False, cascade="all,delete-orphan")

class PlayerProfile(db.Model):
    __tablename__ = "player_profiles"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), unique=True, nullable=False)
    display_name = db.Column(db.String(30), nullable=False, default="Player One")
    avatar = db.Column(db.String(12), default="👾")
    bio = db.Column(db.String(160), default="")

class PlayerStatistics(db.Model):
    __tablename__ = "player_statistics"
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), primary_key=True)
    games_played = db.Column(db.Integer, default=0)
    wins = db.Column(db.Integer, default=0)
    losses = db.Column(db.Integer, default=0)
    total_score = db.Column(db.BigInteger, default=0)

class Room(db.Model):
    __tablename__ = "rooms"
    id = db.Column(db.String(36), primary_key=True, default=uid)
    room_code = db.Column(db.String(8), unique=True, nullable=False, index=True)
    host_user_id = db.Column(db.String(36), db.ForeignKey("users.id"))
    status = db.Column(db.String(20), default="waiting")
    max_players = db.Column(db.Integer, nullable=False, default=8)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

class RoomPlayer(db.Model):
    __tablename__ = "room_players"
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.String(36), db.ForeignKey("rooms.id"), nullable=False)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    display_name = db.Column(db.String(30), nullable=False)
    joined_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    __table_args__ = (db.UniqueConstraint("room_id", "user_id"),)

class MatchHistory(db.Model):
    __tablename__ = "game_history"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False, index=True)
    game_type = db.Column(db.String(40), nullable=False)
    result = db.Column(db.String(20), nullable=False)
    score = db.Column(db.Integer, default=0)
    completed_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

class Friend(db.Model):
    __tablename__ = "favourite_players"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(36), db.ForeignKey("users.id"), nullable=False)
    friend_name = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    __table_args__ = (db.UniqueConstraint("user_id", "friend_name"),)

def body():
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}

def number(value, default=0):
    try:
        return max(0, min(int(value), 2_000_000_000))
    except (TypeError, ValueError, OverflowError):
        return default

def parse_date(value):
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(str(value), fmt)
        except ValueError:
            pass
    return datetime.now(timezone.utc)

def room_names(room):
    rows = RoomPlayer.query.filter_by(room_id=room.id).order_by(RoomPlayer.id).all()
    return [p.display_name for p in rows]

def unique_name(room, name):
    taken = set(room_names(room))
    candidate, n = name, 2
    while candidate in taken:
        candidate = f"{name[:27]} {n}"
        n += 1
    return candidate

def get_user(guest_key, create=True):
    if not isinstance(guest_key, str) or not 0 < len(guest_key) <= 80:
        return None
    user = User.query.filter_by(guest_key=guest_key).first()
    if not user and create:
        user = User(guest_key=guest_key)
        db.session.add(user)
        db.session.flush()
        db.session.add(PlayerProfile(user_id=user.id))
        db.session.add(PlayerStatistics(user_id=user.id))
        db.session.commit()
    return user

@app.get("/")
def home():
    return send_from_directory(os.path.join(os.path.dirname(__file__), "..", "frontend"), "index.html")

@app.get("/api/health")
def health():
    return jsonify(status="ok", database=app.config["SQLALCHEMY_DATABASE_URI"].split(":")[0])

@app.post("/api/player/sync")
def sync_player():
    data = body()
    user = get_user(data.get("guest_key"))
    if not user:
        return jsonify(error="guest_key is required"), 400
    profile = user.profile or PlayerProfile(user_id=user.id)
    profile.display_name = str(data.get("name", profile.display_name))[:30] or "Player One"
    profile.avatar = str(data.get("avatar", profile.avatar))[:12]
    profile.bio = str(data.get("bio", profile.bio or ""))[:160]
    stats = user.stats or PlayerStatistics(user_id=user.id)
    stats.games_played = number(data.get("played"), stats.games_played or 0)
    stats.wins = number(data.get("wins"), stats.wins or 0)
    stats.losses = number(data.get("losses"), stats.losses or 0)
    stats.total_score = number(data.get("points"), stats.total_score or 0)
    db.session.add_all([profile, stats])
    if isinstance(data.get("friends"), list):
        Friend.query.filter_by(user_id=user.id).delete()
        names = [str(n).strip()[:30] for n in data["friends"]]
        for n in dict.fromkeys(filter(None, names)):
            db.session.add(Friend(user_id=user.id, friend_name=n))
    if isinstance(data.get("history"), list):
        MatchHistory.query.filter_by(user_id=user.id).delete()
        # the page lists newest first, so insert oldest first
        for h in reversed(data["history"][:200]):
            if isinstance(h, dict):
                db.session.add(MatchHistory(user_id=user.id, game_type=str(h.get("game", "Game"))[:40],
                    result=str(h.get("result", "Completed"))[:20], score=number(h.get("score")),
                    completed_at=parse_date(h.get("date"))))
    db.session.commit()
    return jsonify(user_id=user.id, name=profile.display_name, avatar=profile.avatar, games_played=stats.games_played)

@app.get("/api/player/<guest_key>")
def player_data(guest_key):
    user = get_user(guest_key, create=False)
    if not user:
        return jsonify(error="Player not found"), 404
    return jsonify(
        guest_key=guest_key,
        name=user.profile.display_name if user.profile else "Player One",
        avatar=user.profile.avatar if user.profile else "👾",
        bio=user.profile.bio if user.profile else "",
        played=user.stats.games_played if user.stats else 0,
        wins=user.stats.wins if user.stats else 0,
        losses=user.stats.losses if user.stats else 0,
        points=user.stats.total_score if user.stats else 0,
        friends=[f.friend_name for f in Friend.query.filter_by(user_id=user.id).all()],
        history=[{"game":h.game_type,"result":h.result,"score":h.score,
                  "date":h.completed_at.date().isoformat()} for h in
                 MatchHistory.query.filter_by(user_id=user.id).order_by(MatchHistory.completed_at.desc(), MatchHistory.id.desc()).all()]
    )

@app.post("/api/player/<guest_key>/friends")
def add_friend(guest_key):
    user = get_user(guest_key, create=False)
    name = str((body()).get("name", "")).strip()[:30]
    if not user or not name:
        return jsonify(error="Player and friend name are required"), 400
    if not Friend.query.filter_by(user_id=user.id, friend_name=name).first():
        db.session.add(Friend(user_id=user.id, friend_name=name))
        db.session.commit()
    return jsonify(friends=[f.friend_name for f in Friend.query.filter_by(user_id=user.id).all()])

@app.post("/api/player/<guest_key>/matches")
def add_match(guest_key):
    user = get_user(guest_key, create=False)
    data = body()
    if not user:
        return jsonify(error="Player not found"), 404
    match = MatchHistory(user_id=user.id, game_type=str(data.get("game","Game"))[:40],
                         result=str(data.get("result","Completed"))[:20], score=number(data.get("score")))
    db.session.add(match)
    db.session.commit()
    return jsonify(saved=True, match_id=match.id), 201

@app.post("/api/rooms")
def create_room():
    data = body()
    guest_key = data.get("guest_key")
    user = get_user(guest_key)
    if not user:
        return jsonify(error="guest_key is required"), 400
    code = str(uuid.uuid4()).replace("-", "")[:6].upper()
    while Room.query.filter_by(room_code=code).first():
        code = str(uuid.uuid4()).replace("-", "")[:6].upper()
    room = Room(room_code=code, host_user_id=user.id,
                max_players=max(2, min(10, number(data.get("max_players"), 10))))
    db.session.add(room)
    db.session.flush()
    db.session.add(RoomPlayer(room_id=room.id, user_id=user.id,
                              display_name=user.profile.display_name))
    db.session.commit()
    return jsonify(room_code=code, status=room.status, max_players=room.max_players, players=[user.profile.display_name]), 201

@app.post("/api/rooms/<code>/join")
def join_room_api(code):
    data = body()
    user = get_user(data.get("guest_key"))
    if not user:
        return jsonify(error="guest_key is required"), 400
    room = Room.query.filter(Room.room_code == code.upper(), Room.status.in_(["waiting", "playing"])).first()
    if not room:
        return jsonify(error="Room not found or no longer accepting players"), 404
    existing = RoomPlayer.query.filter_by(room_id=room.id, user_id=user.id).first()
    count = RoomPlayer.query.filter_by(room_id=room.id).count()
    if not existing and count >= room.max_players:
        return jsonify(error="Room is full"), 409
    if not existing:
        db.session.add(RoomPlayer(room_id=room.id, user_id=user.id,
                                  display_name=unique_name(room, user.profile.display_name)))
        db.session.commit()
    if not RoomPlayer.query.filter_by(room_id=room.id, user_id=room.host_user_id).first():
        room.host_user_id = user.id
        db.session.commit()
    players = [p.display_name for p in RoomPlayer.query.filter_by(room_id=room.id).all()]
    return jsonify(room_code=room.room_code, players=players, max_players=room.max_players, is_host=(room.host_user_id == user.id))

@app.get("/api/rooms/<code>")
def room_details(code):
    room = Room.query.filter_by(room_code=code.upper()).first_or_404()
    players = [p.display_name for p in RoomPlayer.query.filter_by(room_id=room.id).all()]
    viewer = get_user(request.args.get("guest_key"), create=False)
    seats = {p.user_id: p.display_name for p in RoomPlayer.query.filter_by(room_id=room.id).all()}
    host_name = seats.get(room.host_user_id, "Room host")
    your_name = seats.get(viewer.id) if viewer else None
    return jsonify(room_code=room.room_code, status=room.status, players=players, max_players=room.max_players,
                   is_host=bool(viewer and room.host_user_id == viewer.id), host_name=host_name, your_name=your_name)

# live connections: socket id -> (room code, user id). Works with one server process.
connections = {}

@socketio.on("room:join")
def socket_room_join(data):
    data = data if isinstance(data, dict) else {}
    code = str(data.get("room_code", "")).upper()
    user = get_user(data.get("guest_key"), create=False)
    room = Room.query.filter_by(room_code=code).first()
    if not user or not room:
        return
    if not RoomPlayer.query.filter_by(room_id=room.id, user_id=user.id).first():
        # reconnecting after a refresh or network drop
        if RoomPlayer.query.filter_by(room_id=room.id).count() >= room.max_players:
            return
        db.session.add(RoomPlayer(room_id=room.id, user_id=user.id,
                                  display_name=unique_name(room, user.profile.display_name)))
        db.session.commit()
    if not RoomPlayer.query.filter_by(room_id=room.id, user_id=room.host_user_id).first():
        room.host_user_id = user.id
        db.session.commit()
    connections[request.sid] = (code, user.id)
    join_room(code)
    emit("room:players", {"room_code": code, "players": room_names(room)}, to=code)

# seconds a dropped player has to come back (page refresh, weak Wi-Fi)
LEAVE_GRACE = int(os.getenv("LEAVE_GRACE", 30))

def remove_player(code, user_id):
    """Take a player out of a room, pass on the host role and end a running game."""
    room = Room.query.filter_by(room_code=code).first()
    if not room:
        return
    player = RoomPlayer.query.filter_by(room_id=room.id, user_id=user_id).first()
    if not player:
        return
    name = player.display_name
    db.session.delete(player)
    db.session.flush()
    remaining = RoomPlayer.query.filter_by(room_id=room.id).order_by(RoomPlayer.id).all()
    if remaining and room.host_user_id == user_id:
        room.host_user_id = remaining[0].user_id
    game = LiveGame.query.filter_by(room_id=room.id).first()
    ended = bool(game and game.status == "running")
    if ended:
        game.status = "finished"
    if ended or not remaining:
        room.status = "waiting"
    db.session.commit()
    for sid, entry in list(connections.items()):
        if entry == (code, user_id):
            connections.pop(sid, None)
            socketio.server.leave_room(sid, code, namespace="/")
    socketio.emit("room:players", {"room_code": code, "players": room_names(room)}, to=code)
    if ended:
        socketio.emit("game:ended", {"message": f"{name} left, so the game ended."}, to=code)

@app.post("/api/rooms/<code>/leave")
def leave_room_api(code):
    user = get_user(body().get("guest_key"), create=False)
    if user:
        remove_player(code.upper(), user.id)
    return jsonify(left=True)

def remove_if_still_gone(entry):
    socketio.sleep(LEAVE_GRACE)
    if entry not in connections.values():
        with app.app_context():
            remove_player(*entry)

def remove_connection(sid):
    entry = connections.pop(sid, None)
    if entry and entry not in connections.values():  # not open in another tab
        socketio.start_background_task(remove_if_still_gone, entry)

@socketio.on("room:leave")
def socket_room_leave(data=None):
    entry = connections.get(request.sid)
    if entry:
        remove_player(*entry)

@socketio.on("disconnect")
def socket_disconnect(reason=None):
    remove_connection(request.sid)


# Persistent server-authoritative game state. A separate table keeps the existing
# player, room, profile, statistics and history schema intact.
class LiveGame(db.Model):
    __tablename__ = "live_games"
    id = db.Column(db.Integer, primary_key=True)
    room_id = db.Column(db.String(36), db.ForeignKey("rooms.id"), unique=True, nullable=False)
    game_type = db.Column(db.String(20), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="running")
    state = db.Column(db.JSON, nullable=False, default=dict)
    updated_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc), onupdate=lambda: datetime.now(timezone.utc))

WORD_ROUNDS = [
    {"word":"PLANET","hint":"A world orbiting a star"},
    {"word":"GALAXY","hint":"A huge collection of stars"},
    {"word":"PUZZLE","hint":"A problem that needs solving"},
    {"word":"ROCKET","hint":"A vehicle used for space travel"},
    {"word":"NEBULA","hint":"A cloud of gas and dust in space"},
    {"word":"PIXEL","hint":"The smallest unit of a digital image"},
    {"word":"CIPHER","hint":"A secret way of writing a message"},
    {"word":"COMET","hint":"An icy object that orbits the sun"},
    {"word":"ORBIT","hint":"The path of one object around another"},
    {"word":"MYSTERY","hint":"Something difficult to explain"},
]
DUO_MISSIONS = [
    {"name":"Neon Vault","icon":"🔐","brief":"Combine two clues to unlock the vault.","clues":["The first digit is 4.","The second digit is 2."],"answer":"42"},
    {"name":"Space Rescue","icon":"🚀","brief":"Decode the rescue sequence.","clues":["The launch sequence begins with 3.","The final control code is 7."],"answer":"37"},
    {"name":"Mystery Files","icon":"🗂️","brief":"Compare evidence and identify the missing item.","clues":["The object was last seen near the library.","The missing object is a BLUE KEY."],"answer":"BLUE KEY"},
    {"name":"The Maze","icon":"🌀","brief":"One player reads the map; one follows directions.","clues":["Start at A. Move right, then down.","The exit is at C2."],"answer":"C2"},
    {"name":"Brain Sync","icon":"🧠","brief":"Combine the pattern clues to complete the sequence.","clues":["The pattern starts 2, 4.","Add two each time. Next is 6."],"answer":"6"},
]
AGENT_WORDS = [("SUNRISE","SUNSET"),("PIZZA","BURGER"),("OCEAN","RIVER"),("GUITAR","PIANO"),("CASTLE","PALACE")]

def socket_identity():
    entry = connections.get(request.sid)
    if not entry:
        return None, None, None
    code, user_id = entry
    room = Room.query.filter_by(room_code=code).first()
    user = db.session.get(User, user_id)
    return room, user, code

def live_game_for(room):
    return LiveGame.query.filter_by(room_id=room.id).first()

def record_finished_match(room, game, winner_ids):
    state = dict(game.state or {})
    if state.get("recorded"):
        return
    scores = state.get("scores", {})
    for player in RoomPlayer.query.filter_by(room_id=room.id).all():
        user = db.session.get(User, player.user_id)
        if not user:
            continue
        stats = user.stats
        if not stats:
            stats = PlayerStatistics(user_id=user.id)
            db.session.add(stats)
        score = int(scores.get(user.id, 0) or 0)
        won = user.id in winner_ids
        stats.games_played = (stats.games_played or 0) + 1
        stats.wins = (stats.wins or 0) + (1 if won else 0)
        stats.losses = (stats.losses or 0) + (0 if won else 1)
        stats.total_score = (stats.total_score or 0) + score
        db.session.add(MatchHistory(user_id=user.id, game_type={"word":"Word Chaos","agent":"Secret Agent","duo":"Duo Trouble"}.get(game.game_type, game.game_type), result="Win" if won else "Played", score=score))
    state["recorded"] = True
    game.state = state
    db.session.commit()

def emit_game_state(room, game):
    players = RoomPlayer.query.filter_by(room_id=room.id).order_by(RoomPlayer.id).all()
    state = game.state or {}
    for player in players:
        sockets = [sid for sid, entry in connections.items() if entry == (room.room_code, player.user_id)]
        private = dict(state)
        private.pop("roles", None)
        private.pop("private_clues", None)
        if game.game_type == "word":
            raw = list(state.get("question", "PLAY"))
            random.shuffle(raw)
            private["scramble"] = " ".join(raw)
            private.pop("question", None)
        if game.game_type == "duo":
            private.pop("answer", None)
        private["players"] = [{"id":p.user_id,"name":p.display_name,"score":state.get("scores",{}).get(p.user_id,0)} for p in players]
        private["you"] = player.user_id
        if game.game_type == "agent":
            private.pop("roles", None)
            private.pop("votes", None)
            private["role"] = (state.get("roles") or {}).get(player.user_id, "")
            private["my_word"] = (state.get("private_clues") or {}).get(player.user_id, "")
            private["has_clued"] = any(c.get("id") == player.user_id for c in state.get("clues", []))
            private["has_voted"] = player.user_id in (state.get("votes") or {})
        if game.game_type == "duo":
            idx = next((i for i,p in enumerate(players) if p.user_id == player.user_id), 0)
            clues = state.get("private_clues") or {}
            private["my_clue"] = clues.get(player.user_id, "")
            private["partner_name"] = next((p.display_name for p in players if p.user_id != player.user_id), "Partner")
        for sid in sockets:
            socketio.emit("game:state", {"game":game.game_type,"state":private}, to=sid)

@socketio.on("game:start")
def game_start(data):
    data = data if isinstance(data, dict) else {}
    room, user, code = socket_identity()
    if not room or not user:
        emit("game:error", {"message":"Join the room before starting a game."})
        return
    if room.host_user_id != user.id:
        emit("game:error", {"message":"Only the room host can start the game."})
        return
    kind = str(data.get("game", ""))
    players = RoomPlayer.query.filter_by(room_id=room.id).order_by(RoomPlayer.id).all()
    minimum = {"word":2,"agent":3,"duo":2}.get(kind)
    maximum = {"word":10,"agent":10,"duo":2}.get(kind)
    if not minimum:
        emit("game:error", {"message":"Unknown game selected."})
        return
    if len(players) < minimum or len(players) > maximum:
        emit("game:error", {"message":f"{kind.title()} needs {minimum}–{maximum} players; this room has {len(players)}."})
        return
    ids = [p.user_id for p in players]
    scores = {pid:0 for pid in ids}
    if kind == "word":
        q = WORD_ROUNDS[0]
        state = {"round":1,"total_rounds":len(WORD_ROUNDS),"question":q["word"],"hint":q["hint"],"scores":scores,"answered":[],"phase":"playing"}
    elif kind == "agent":
        civilian, spy = AGENT_WORDS[uuid.uuid4().int % len(AGENT_WORDS)]
        spy_id = ids[uuid.uuid4().int % len(ids)]
        roles = {pid:("agent" if pid == spy_id else "crew") for pid in ids}
        private = {pid:(spy if pid == spy_id else civilian) for pid in ids}
        state = {"round":1,"phase":"clues","scores":scores,"roles":roles,"private_clues":private,"clues":[],"votes":{},"players":[{"id":p.user_id,"name":p.display_name} for p in players]}
    else:
        mission = DUO_MISSIONS[0]
        private = {ids[0]:mission["clues"][0],ids[1]:mission["clues"][1]}
        state = {"round":1,"total_rounds":len(DUO_MISSIONS),"mission":mission["name"],"icon":mission["icon"],"brief":mission["brief"],"answer":mission["answer"],"scores":scores,"private_clues":private,"phase":"playing"}
    game = live_game_for(room)
    if not game:
        game = LiveGame(room_id=room.id,game_type=kind,state=state)
        db.session.add(game)
    else:
        game.game_type, game.state, game.status = kind, state, "running"
    room.status = "playing"
    db.session.commit()
    emit_game_state(room, game)
    socketio.emit("game:started", {"game":kind,"room_code":code}, to=code)

@socketio.on("game:word:answer")
def word_answer(data):
    room,user,code = socket_identity()
    if not room or not user: return
    game = live_game_for(room)
    if not game or game.game_type != "word" or game.status != "running": return
    state = copy.deepcopy(game.state or {})
    if state.get("phase") != "playing" or user.id in state.get("answered", []): return
    correct = str((data or {}).get("answer", "")).strip().upper() == state.get("question")
    if correct: state.setdefault("scores", {})[user.id] = state.get("scores", {}).get(user.id,0) + 100
    state.setdefault("answered", []).append(user.id)
    state["last_result"] = {"player":user.profile.display_name,"correct":correct}
    players = RoomPlayer.query.filter_by(room_id=room.id).count()
    if len(state["answered"]) >= players:
        state["phase"] = "round_complete"
    game.state = state; db.session.commit(); emit_game_state(room,game)

@socketio.on("game:word:next")
def word_next(data=None):
    room,user,code = socket_identity()
    if not room or not user or room.host_user_id != user.id: return
    game = live_game_for(room)
    if not game or game.game_type != "word": return
    state = dict(game.state or {})
    nxt = int(state.get("round",1))
    winners = set()
    if nxt >= len(WORD_ROUNDS):
        state["phase"] = "finished"; game.status = "finished"
        high = max(state.get("scores", {}).values() or [0])
        winners = {pid for pid,score in state.get("scores", {}).items() if score == high and high > 0}
    else:
        q = WORD_ROUNDS[nxt]
        state.update({"round":nxt+1,"question":q["word"],"hint":q["hint"],"answered":[],"phase":"playing"})
    game.state=state; db.session.commit()
    if state.get("phase") == "finished": record_finished_match(room, game, winners)
    emit_game_state(room,game)

@socketio.on("game:agent:clue")
def agent_clue(data):
    room,user,code=socket_identity()
    if not room or not user:return
    game=live_game_for(room)
    if not game or game.game_type!="agent" or game.state.get("phase")!="clues":return
    state=dict(game.state); clues=list(state.get("clues",[]))
    if any(c.get("id")==user.id for c in clues):return
    clue = str((data or {}).get("clue", "")).strip()[:120]
    if not clue:
        emit("game:error", {"message":"Write a clue before submitting."})
        return
    clues.append({"id":user.id,"name":user.profile.display_name,"text":clue})
    state["clues"]=clues
    if len(clues)>=RoomPlayer.query.filter_by(room_id=room.id).count():state["phase"]="voting"
    game.state=state;db.session.commit();emit_game_state(room,game)

@socketio.on("game:agent:vote")
def agent_vote(data):
    room,user,code=socket_identity()
    if not room or not user:return
    game=live_game_for(room)
    if not game or game.game_type!="agent" or game.state.get("phase")!="voting":return
    target=str((data or {}).get("target","")); valid={p.user_id for p in RoomPlayer.query.filter_by(room_id=room.id).all()}
    if target not in valid or target==user.id:return
    state=dict(game.state); votes=dict(state.get("votes",{}))
    if user.id in votes:
        return
    votes[user.id]=target;state["votes"]=votes
    if len(votes)>=len(valid):
        spy=next((pid for pid,role in state.get("roles",{}).items() if role=="agent"),None)
        caught=max(set(votes.values()),key=list(votes.values()).count) if votes else None
        state["phase"]="finished";state["spy_name"]=next((p.display_name for p in RoomPlayer.query.filter_by(room_id=room.id).all() if p.user_id==spy),"Unknown")
        state["caught_name"]=next((p.display_name for p in RoomPlayer.query.filter_by(room_id=room.id).all() if p.user_id==caught),"No one")
        state["result"]="Crew wins" if caught==spy else "Agent wins"
        game.status="finished"
        winners = set(valid) - {spy} if caught == spy else {spy}
    game.state=state;db.session.commit()
    if state.get("phase") == "finished": record_finished_match(room,game,winners)
    emit_game_state(room,game)

@socketio.on("game:duo:answer")
def duo_answer(data):
    room,user,code=socket_identity()
    if not room or not user:return
    game=live_game_for(room)
    if not game or game.game_type!="duo" or game.status!="running":return
    state=dict(game.state or {})
    if str((data or {}).get("answer"," ")).strip().upper()==str(state.get("answer","")).upper():
        state["phase"]="mission_complete";state["message"]="Mission complete! You solved it together."
        state["scores"]={pid:int(score or 0)+250 for pid,score in state.get("scores",{}).items()}
    else: state["message"]="Not quite. Combine both private clues and try again."
    game.state=state;db.session.commit();emit_game_state(room,game)

@socketio.on("game:duo:next")
def duo_next(data=None):
    room,user,code=socket_identity()
    if not room or not user or room.host_user_id!=user.id:return
    game=live_game_for(room)
    if not game or game.game_type!="duo":return
    state=dict(game.state or {});nxt=int(state.get("round",1))
    if nxt>=len(DUO_MISSIONS):
        state["phase"]="finished";game.status="finished"
    else:
        m=DUO_MISSIONS[nxt];players=RoomPlayer.query.filter_by(room_id=room.id).order_by(RoomPlayer.id).all()
        state.update({"round":nxt+1,"mission":m["name"],"icon":m["icon"],"brief":m["brief"],"answer":m["answer"],"private_clues":{players[0].user_id:m["clues"][0],players[1].user_id:m["clues"][1]},"phase":"playing","message":""})
    game.state=state;db.session.commit()
    if state.get("phase") == "finished":
        record_finished_match(room,game,{p.user_id for p in RoomPlayer.query.filter_by(room_id=room.id).all()})
    emit_game_state(room,game)


with app.app_context():
    db.create_all()

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=False, allow_unsafe_werkzeug=True)

