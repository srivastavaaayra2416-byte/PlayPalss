# PLAYPALS — multiplayer gameflow update

This project keeps the neon arcade frontend and adds a Flask + Socket.IO game server. The server owns answers, roles, votes, scores and match completion; clients only send player actions and render their private state.

## Project layout

- `frontend/index.html` — neon arcade UI, room lobby and all three online games
- `backend/app.py` — Flask API, database models and Socket.IO game engine
- `requirements.txt` — server dependencies
- `render.yaml` — Render web service and PostgreSQL database configuration

## Run locally

From the project root:

```bash
python -m venv .venv
# Windows PowerShell: .venv\\Scripts\\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python backend/app.py
```

Open `http://127.0.0.1:5000` in two or more separate browser profiles/devices. Each browser gets its own player identity. For local testing, use a second browser/incognito window to join with the room code.

## Deploy on Render

The included `render.yaml` is configured for a single Gunicorn worker and a persistent PostgreSQL database. Keep one worker: Socket.IO room membership is held in process memory, so multiple workers would split the live room state.

1. Replace the repository contents with this project folder's contents.
2. Commit and push the files to GitHub.
3. In Render, create/update the service from the repository and let the Blueprint settings apply.
4. Confirm the deploy log finishes successfully, then open the Render URL.
5. Test with separate browsers/devices. Do not test multiplayer using two tabs sharing the same browser profile because they share the same saved player identity.

## Gameflow

1. A player creates a room and shares the six-character code.
2. Other players enter the code and join.
3. The host chooses a game and presses **Start Game**. The server checks the host and player count.
4. Every connected player receives their own game state. Secret Agent roles/words and Duo Trouble clues are sent privately.
5. The server validates answers, prevents duplicate answers/clues/votes, updates scores and records completed matches.
6. Players can return to the lobby after the game ends and the host can start another game.

## Game rules implemented

- **Word Chaos:** 10 rounds, 20-second client countdown, server-checked answers, +100 points for a correct answer, host-controlled next round, shared score board. The host timer advances a round if not everyone answers before time runs out.
- **Secret Agent:** 3–10 players, one different-word agent, private words, one clue per player, one vote per player, then result reveal and match recording.
- **Duo Trouble:** exactly 2 players, five missions, separate private clues, shared answer, +250 points per completed mission, host-controlled next mission.

## Important verification note

The Python and JavaScript source syntax checks passed when this package was prepared. A live server/database integration test could not be run in the preparation environment because the required Python packages could not be downloaded there. After deployment, use the two-browser test above to verify the Render service and database connection.

## Host identity and start permissions
- The player who creates a room is its permanent host for that room.
- Joining a room never grants host permissions, and the frontend re-checks the host role against `GET /api/rooms/<code>?guest_key=...` when the live connection is established and before a start request.
- The server independently checks `room.host_user_id` for every `game:start` event. A non-host cannot start a game by changing browser state or calling the event manually.
- In the lobby, the host is labelled `HOST`; non-hosts see that the room creator must start the game.
