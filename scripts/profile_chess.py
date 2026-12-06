#!/usr/bin/env python3
"""Validate community chess moves and regenerate the README board."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import chess
import chess.svg

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
STATE = ROOT / "chess" / "state.json"
BOARD_SVG = ROOT / "chess" / "board.svg"
START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
START_MARKER = "<!-- CHESS_START -->"
END_MARKER = "<!-- CHESS_END -->"


def read_state() -> dict:
    if STATE.exists():
        data = json.loads(STATE.read_text(encoding="utf-8"))
    else:
        data = {"start_fen": START_FEN, "moves": []}
    start_fen = data.get("start_fen", START_FEN)
    board = chess.Board(start_fen)
    if not board.is_valid():
        raise ValueError("The saved starting position is invalid.")
    for item in data.get("moves", []):
        move = chess.Move.from_uci(item["uci"])
        if move not in board.legal_moves:
            raise ValueError(f"Saved game contains an illegal move: {item['uci']}")
        board.push(move)
    return {"start_fen": start_fen, "moves": data.get("moves", [])}, board


def game_status(board: chess.Board) -> str:
    if board.is_checkmate():
        return f"Checkmate — {'Black' if board.turn == chess.WHITE else 'White'} wins."
    if board.is_stalemate():
        return "Draw — stalemate."
    if board.is_insufficient_material():
        return "Draw — insufficient material."
    if board.is_seventyfive_moves():
        return "Draw — 75-move rule."
    if board.is_fivefold_repetition():
        return "Draw — fivefold repetition."
    turn = "White" if board.turn == chess.WHITE else "Black"
    return f"{turn} to move" + (" · Check" if board.is_check() else ".")


def make_issue_link(owner: str, repo: str, move: chess.Move) -> str:
    title = f"chess|move|{move.uci()}"
    body = "Submit this issue to play the selected legal move. The move is checked against the latest board position."
    query = urlencode({"title": title, "body": body})
    return f"https://github.com/{owner}/{repo}/issues/new?{query}"


def render_board(board: chess.Board) -> str:
    """Write a full-size, self-contained SVG board and return its README embed."""
    svg = chess.svg.board(
        board=board,
        size=640,
        coordinates=True,
        colors={
            "square light": "#F0D9B5",
            "square dark": "#B58863",
            "margin": "#252A34",
            "coord": "#F8F9FA",
        },
    )
    BOARD_SVG.parent.mkdir(parents=True, exist_ok=True)
    BOARD_SVG.write_text(svg, encoding="utf-8")
    version = hashlib.sha256(board.fen().encode("utf-8")).hexdigest()[:12]
    return "\n".join([
        '<p align="center">',
        f'  <img src="./chess/board.svg?v={version}" alt="Community chess board" width="640" />',
        '</p>',
    ])

def render_section(state: dict, board: chess.Board) -> str:
    owner = os.getenv("GITHUB_REPOSITORY_OWNER", "Iamm3taphorical")
    repository = os.getenv("GITHUB_REPOSITORY", f"{owner}/Iamm3taphorical").split("/", 1)[-1]
    status = game_status(board)
    lines = [
        START_MARKER,
        "",
        "## Community Chess Tournament",
        "",
        "Choose a legal move below, create the pre-filled GitHub Issue, and submit it. GitHub Actions validates the move, updates the board, and closes the issue automatically.",
        "",
        f"**Status:** {status}",
        "",
        render_board(board),
        "",
    ]

    if not board.is_game_over(claim_draw=False):
        grouped: dict[str, list[str]] = defaultdict(list)
        legal_moves = sorted(
            list(board.legal_moves),
            key=lambda move: (move.from_square, move.to_square, move.promotion or 0),
        )
        for move in legal_moves:
            source = chess.square_name(move.from_square).upper()
            target = chess.square_name(move.to_square)
            san = board.san(move)
            link = make_issue_link(owner, repository, move)
            grouped[source].append(f"[{target} ({san})]({link})")
        lines.extend(["**Available legal moves**", "", "| From | Legal moves |", "|---|---|"])
        for source, options in grouped.items():
            lines.append(f"| {source} | " + " · ".join(options) + " |")
    else:
        lines.extend(["The game is finished. To start another game, reset `chess/state.json` to an empty move list and run the chess workflow manually.", ""])

    moves = state.get("moves", [])
    if moves:
        lines.extend(["", "**Recent moves**", "", "| Ply | Move | Player |", "|---:|---|---|"])
        for ply, item in list(enumerate(moves, start=1))[-8:]:
            player = item.get("player", "Unknown")
            lines.append(f"| {ply} | {item.get('san', item['uci'])} | [@{player}](https://github.com/{player}) |")
    lines.extend(["", "> Moves are validated with `python-chess`; illegal, stale, or out-of-turn moves are rejected without changing the board.", "", END_MARKER])
    return "\n".join(lines)


def write_readme(section: str) -> None:
    content = README.read_text(encoding="utf-8")
    start = content.find(START_MARKER)
    end = content.find(END_MARKER)
    if start < 0 or end < 0 or end < start:
        raise ValueError("README chess markers are missing or malformed.")
    end += len(END_MARKER)
    README.write_text(content[:start] + section + content[end:], encoding="utf-8")


def set_output(**values: str) -> None:
    output_path = os.getenv("GITHUB_OUTPUT")
    if not output_path:
        return
    with open(output_path, "a", encoding="utf-8") as handle:
        for key, value in values.items():
            safe = str(value).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
            handle.write(f"{key}={safe}\n")


def apply_move(title: str, actor: str) -> int:
    try:
        parts = title.split("|")
        if len(parts) != 3 or parts[0].lower() != "chess" or parts[1].lower() != "move":
            raise ValueError("Issue title must use the format chess|move|e2e4.")
        uci = parts[2].strip().lower()
        state, board = read_state()
        try:
            move = chess.Move.from_uci(uci)
        except ValueError as exc:
            raise ValueError("That move is not valid UCI notation.") from exc
        if move not in board.legal_moves:
            raise ValueError("That move is illegal or it is not your turn. Refresh the README and choose a currently listed move.")
        san = board.san(move)
        board.push(move)
        state["moves"].append({
            "uci": uci,
            "san": san,
            "player": actor or "Unknown",
            "played_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        })
        STATE.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        write_readme(render_section(state, board))
        message = f"Accepted **{san}** ({uci}). {game_status(board)}"
        set_output(accepted="true", message=message, san=san)
        print(message)
        return 0
    except Exception as exc:  # Invalid user input is a normal, handled result.
        message = str(exc).replace("\n", " ")
        set_output(accepted="false", message=message, san="")
        print(f"Rejected chess move: {message}")
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("render", help="Regenerate the board from the saved move history")
    apply_parser = sub.add_parser("apply", help="Validate and apply a move from a GitHub Issue")
    apply_parser.add_argument("--title", default=os.getenv("ISSUE_TITLE", ""))
    apply_parser.add_argument("--actor", default=os.getenv("ISSUE_AUTHOR", "Unknown"))
    args = parser.parse_args()

    if args.command == "render":
        state, board = read_state()
        write_readme(render_section(state, board))
        print("README chess board regenerated.")
        return 0
    return apply_move(args.title, args.actor)


if __name__ == "__main__":
    raise SystemExit(main())
