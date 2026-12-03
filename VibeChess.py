# -*- coding: utf-8 -*-
"""
Шуточные шахматы.
 * после КАЖДОГО хода - значки «!!» на весь экран + brilliant.wav
 * на мате - видео на повторе на весь экран на максимальной громкости (Esc / клик - закрыть)
 * кнопка «Настройки»: лёгкий режим, игра с самим собой, обычная игра, оценка ходов (Stockfish)

Установка:
    pip install python-chess python-vlc      (и установленный VLC той же разрядности, что и Python)
Рядом со скриптом должны лежать:
    brilliant.wav, видео (любой .mp4), для оценки ходов - stockfish.exe
"""
import glob
import json
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

import chess
import chess.engine

HERE = os.path.dirname(os.path.abspath(__file__))
WAV = os.path.join(HERE, "brilliant.wav")
VIDEO_NAME = "video_2026-12-03_19-24-52.mp4"   # если нет - берётся первый видеофайл рядом
SETTINGS_FILE = os.path.join(HERE, "settings.json")
MATE_VIDEO_VOLUME = 100                         # громкость VLC (100 = максимум без искажений, до 200)

# ---------- внешний вид ----------
CELL = 46
LIGHT, DARK = "#f7e7c6", "#d19a66"
HL_MOVE, HL_CHECK, HL_SEL = "#c8d65a", "#e8584f", "#9ccc65"
BRILLIANT = "#1fa9c1"
ICONS_PER_MOVE = 40
ICON_LIFETIME_MS = 1900

GLYPHS = {
    "P": "♙", "N": "♘", "B": "♗", "R": "♖", "Q": "♕", "K": "♔",
    "p": "♟", "n": "♞", "b": "♝", "r": "♜", "q": "♛", "k": "♚",
}
VALUES = {chess.PAWN: 100, chess.KNIGHT: 320, chess.BISHOP: 330,
          chess.ROOK: 500, chess.QUEEN: 900, chess.KING: 0}

# оценка хода: (значок, цвет, название)
BADGES = {
    "brilliant":  ("!!", "#1fa9c1", "Блестящий ход"),
    "best":       ("★",  "#7cb342", "Лучший ход"),
    "excellent":  ("!",  "#96bc4b", "Сильный ход"),
    "good":       ("✓",  "#8aa86b", "Хороший ход"),
    "theory":     ("Т",  "#a88865", "Теория"),
    "inaccuracy": ("?!", "#f0b72f", "Неточность"),
    "mistake":    ("?",  "#e58f2a", "Ошибка"),
    "blunder":    ("??", "#ca3431", "Зевок"),
}

DEFAULT_SETTINGS = {"easy": False, "self_play": False, "normal": False,
                    "eval": False, "stockfish_path": ""}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            s.update(json.load(f))
    except Exception:
        pass
    return s


def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------- звук и громкость ----------
def play_sound():
    if not os.path.exists(WAV):
        return
    try:
        if sys.platform.startswith("win"):
            import winsound
            winsound.PlaySound(WAV, winsound.SND_FILENAME | winsound.SND_ASYNC)
        elif sys.platform == "darwin":
            subprocess.Popen(["afplay", WAV])
        else:
            for player in (["paplay", WAV], ["aplay", "-q", WAV]):
                try:
                    subprocess.Popen(player)
                    break
                except FileNotFoundError:
                    continue
    except Exception:
        pass


def stop_sound():
    if sys.platform.startswith("win"):
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass


def system_volume_max():
    """Windows: 50 раз 'громкость +' = 100% (заодно снимает mute)."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        for _ in range(50):
            ctypes.windll.user32.keybd_event(0xAF, 0, 0, 0)   # VK_VOLUME_UP
            ctypes.windll.user32.keybd_event(0xAF, 0, 2, 0)
    except Exception:
        pass


# ---------- видео на мате ----------
def find_video():
    pref = os.path.join(HERE, VIDEO_NAME)
    if os.path.exists(pref):
        return pref
    for ext in ("*.mp4", "*.mkv", "*.webm", "*.avi", "*.mov"):
        files = glob.glob(os.path.join(HERE, ext))
        if files:
            return files[0]
    return None


class MateVideo:
    def __init__(self, root):
        self.root = root
        self.win = None
        self.player = None

    def play(self):
        self.stop()
        path = find_video()
        if not path:
            messagebox.showinfo("Мат!", "Положите видео (.mp4) рядом со скриптом.")
            return
        system_volume_max()
        try:
            import vlc
        except Exception:
            # без python-vlc: просто открываем в плеере по умолчанию (без зацикливания)
            try:
                os.startfile(path)
            except Exception:
                pass
            return

        win = tk.Toplevel(self.root)
        self.win = win
        win.configure(bg="black")
        win.attributes("-fullscreen", True)
        win.attributes("-topmost", True)
        for ev in ("<Escape>", "<Button-1>", "<Key>"):
            win.bind(ev, lambda e: self.stop())
        win.protocol("WM_DELETE_WINDOW", self.stop)
        win.update_idletasks()
        win.focus_force()
        try:
            inst = vlc.Instance("--input-repeat=999999", "--no-video-title-show",
                                "--no-osd")
            player = inst.media_player_new()
            player.set_media(inst.media_new(path))
            if sys.platform.startswith("win"):
                player.set_hwnd(win.winfo_id())
            elif sys.platform == "darwin":
                player.set_nsobject(win.winfo_id())
            else:
                player.set_xwindow(win.winfo_id())
            player.video_set_mouse_input(False)   # клики идут в Tk -> можно закрыть
            player.video_set_key_input(False)
            player.play()
            player.audio_set_mute(False)
            player.audio_set_volume(MATE_VIDEO_VOLUME)
            self.player = player
            self._inst = inst
            # на всякий случай повторно выставляем громкость после старта
            self.root.after(500, lambda: self.player and self.player.audio_set_volume(MATE_VIDEO_VOLUME))
        except Exception as e:
            self.stop()
            messagebox.showerror("VLC", f"Не удалось запустить видео через VLC:\n{e}\n\n"
                                        "Установите VLC (той же разрядности, что и Python).")

    def stop(self):
        if self.player is not None:
            try:
                self.player.stop()
                self.player.release()
            except Exception:
                pass
            self.player = None
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
            self.win = None


# ---------- бот ----------
def evaluate(board):
    if board.is_checkmate():
        return -99999 if board.turn else 99999
    if board.is_stalemate() or board.is_insufficient_material():
        return 0
    score = 0
    for sq, piece in board.piece_map().items():
        v = VALUES[piece.piece_type]
        f, r = chess.square_file(sq), chess.square_rank(sq)
        v += int(10 - (abs(3.5 - f) + abs(3.5 - r)) * 2)
        score += v if piece.color == chess.WHITE else -v
    return score


def minimax(board, depth, alpha, beta):
    if depth == 0 or board.is_game_over():
        return evaluate(board)
    if board.turn == chess.WHITE:
        best = -10**9
        for m in board.legal_moves:
            board.push(m)
            best = max(best, minimax(board, depth - 1, alpha, beta))
            board.pop()
            alpha = max(alpha, best)
            if beta <= alpha:
                break
        return best
    best = 10**9
    for m in board.legal_moves:
        board.push(m)
        best = min(best, minimax(board, depth - 1, alpha, beta))
        board.pop()
        beta = min(beta, best)
        if beta <= alpha:
            break
    return best


def bot_move(board):
    moves = list(board.legal_moves)
    random.shuffle(moves)
    best_m, best_s = None, 10**9
    for m in moves:
        board.push(m)
        s = minimax(board, 2, -10**9, 10**9)
        board.pop()
        if s < best_s:
            best_m, best_s = m, s
    return best_m


def easy_bot_move(board):
    """Очень слабый бот: почти всегда случайный ход, иногда берёт фигуру."""
    moves = list(board.legal_moves)
    if random.random() < 0.8:
        return random.choice(moves)
    caps = [m for m in moves if board.is_capture(m)]
    return random.choice(caps or moves)


# ---------- оценка ходов ----------
def win_pct(cp):
    cp = max(-1000, min(1000, cp))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def is_brilliant(before, move, loss, cp_before_mover, cp_after_mover):
    """Грубая эвристика: жертва фигуры (>= ~минор) при почти идеальном ходе, без проигрыша."""
    if loss > 2 or cp_after_mover < -50 or cp_before_mover > 600:
        return False
    mover = before.turn
    piece = before.piece_at(move.from_square)
    if piece is None or piece.piece_type in (chess.PAWN, chess.KING):
        return False
    captured = before.piece_at(move.to_square)
    gain = VALUES[captured.piece_type] if captured else 0
    my = VALUES[piece.piece_type]
    after = before.copy()
    after.push(move)
    attackers = after.attackers(not mover, move.to_square)
    if not attackers:
        return False
    low = min(20000 if after.piece_at(a).piece_type == chess.KING
              else VALUES[after.piece_at(a).piece_type] for a in attackers)
    defended = bool(after.attackers(mover, move.to_square))
    if my - gain < 250:
        return False
    return (not defended) or low < my


def classify(before, move, cp_before_w, cp_after_w, best_move, ply):
    mover = before.turn
    sign = 1 if mover == chess.WHITE else -1
    cb, ca = sign * cp_before_w, sign * cp_after_w
    loss = max(0.0, win_pct(cb) - win_pct(ca))
    if move == best_move:
        loss = 0.0
    if ply > 10 and is_brilliant(before, move, loss, cb, ca):
        return "brilliant", loss
    if ply <= 10 and loss < 4:
        return "theory", loss
    if move == best_move or loss < 0.3:
        return "best", loss
    if loss < 2:
        return "excellent", loss
    if loss < 5:
        return "good", loss
    if loss < 10:
        return "inaccuracy", loss
    if loss < 20:
        return "mistake", loss
    return "blunder", loss


def find_stockfish():
    pats = [os.path.join(HERE, "stockfish*.exe"),
            os.path.join(HERE, "stockfish", "**", "stockfish*.exe"),
            os.path.join(HERE, "stockfish*", "stockfish*.exe"),
            os.path.join(HERE, "stockfish")]
    for p in pats:
        for f in glob.glob(p, recursive=True):
            if os.path.isfile(f):
                return f
    return shutil.which("stockfish")


class Analyzer(threading.Thread):
    """Фоновый поток со Stockfish, чтобы окно не зависало."""
    def __init__(self, path, results):
        super().__init__(daemon=True)
        self.path = path
        self.results = results
        self.q = queue.Queue()
        self.cache = {}

    def submit(self, job):
        self.q.put(job)

    def stop(self):
        self.q.put(None)

    def _eval(self, engine, board):
        key = board.epd()
        if key in self.cache:
            return self.cache[key]
        if board.is_checkmate():
            res = (-10000 if board.turn == chess.WHITE else 10000, None)
        elif board.is_game_over():
            res = (0, None)
        else:
            info = engine.analyse(board, chess.engine.Limit(time=0.15))
            cp = info["score"].white().score(mate_score=10000)
            pv = info.get("pv") or [None]
            res = (cp, pv[0])
        self.cache[key] = res
        return res

    def run(self):
        try:
            engine = chess.engine.SimpleEngine.popen_uci(self.path)
        except Exception as e:
            self.results.put({"kind": "error", "text": str(e)})
            return
        try:
            while True:
                job = self.q.get()
                if job is None:
                    break
                try:
                    before = chess.Board(job["fen"])
                    if job["kind"] == "pos":
                        cp, _ = self._eval(engine, before)
                        self.results.put({"kind": "pos", "game": job["game"], "cp": cp})
                        continue
                    move = chess.Move.from_uci(job["uci"])
                    san = before.san(move)
                    cp_b, best = self._eval(engine, before)
                    after = before.copy()
                    after.push(move)
                    cp_a, _ = self._eval(engine, after)
                    label, loss = classify(before, move, cp_b, cp_a, best, job["ply"])
                    self.results.put({"kind": "move", "game": job["game"], "ply": job["ply"],
                                      "sq": move.to_square, "label": label, "san": san,
                                      "loss": loss, "cp": cp_a})
                except Exception:
                    continue
        finally:
            try:
                engine.quit()
            except Exception:
                pass


# ---------- значки brilliant на весь экран ----------
class BrilliantStorm:
    def __init__(self, root):
        self.root = root
        self.windows = []

    def _make_icon(self, x, y, size):
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        key = "#010203"
        w.configure(bg=key)
        try:
            w.attributes("-transparentcolor", key)
        except tk.TclError:
            pass
        w.geometry(f"{size}x{size}+{x}+{y}")
        c = tk.Canvas(w, width=size, height=size, bg=key, highlightthickness=0)
        c.pack()
        c.create_oval(1, 1, size - 2, size - 2, fill=BRILLIANT, outline="")
        bw, bh, sq = size * 0.15, size * 0.40, size * 0.12
        for cx in (size * 0.36, size * 0.64):
            top = size * 0.20
            c.create_rectangle(cx - bw / 2, top, cx + bw / 2, top + bh,
                               fill="white", outline="white")
            c.create_rectangle(cx - sq / 2, size * 0.70 - sq / 2,
                               cx + sq / 2, size * 0.70 + sq / 2,
                               fill="white", outline="white")
        self.windows.append(w)

    def clear(self):
        for w in self.windows:
            try:
                w.destroy()
            except tk.TclError:
                pass
        self.windows.clear()

    def fire(self):
        self.clear()
        play_sound()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        cols = 8
        rows = max(4, int(cols * sh / sw) + 1)
        base = int(max(sw / cols, sh / rows) * 1.05)
        spots = []
        for r in range(rows):
            for c in range(cols):
                spots.append((int(c * sw / cols + random.randint(-20, 20)),
                              int(r * sh / rows + random.randint(-20, 20))))
        random.shuffle(spots)
        for i, (x, y) in enumerate(spots[:ICONS_PER_MOVE]):
            size = int(base * random.uniform(0.8, 1.3))
            self.root.after(i * 18, lambda x=x, y=y, s=size: self._make_icon(x, y, s))
        self.root.after(ICON_LIFETIME_MS, self.clear)


# ---------- приложение ----------
class ChessApp:
    def __init__(self, root):
        self.root = root
        root.title("Шахматы — игра против бота")
        root.resizable(False, False)
        self.settings = load_settings()
        self.storm = BrilliantStorm(root)
        self.video = MateVideo(root)
        self.results = queue.Queue()
        self.analyzer = None
        self.settings_win = None
        self.game_id = 0
        self.badge = None            # (square, label)
        self.bar_cp = 0

        self.status = tk.Label(root, text="", font=("Segoe UI", 12, "bold"))
        self.status.pack(pady=(8, 0))
        self.eval_label = tk.Label(root, text=" ", font=("Segoe UI", 10), fg="#444")
        self.eval_label.pack(pady=(0, 4))

        mid = tk.Frame(root)
        mid.pack(padx=12)
        size = CELL * 8
        self.bar = tk.Canvas(mid, width=26, height=size, highlightthickness=1,
                             highlightbackground="#888")
        self.bar.grid(row=0, column=0, padx=(0, 6))
        self.canvas = tk.Canvas(mid, width=size, height=size,
                                highlightthickness=1, highlightbackground="#888")
        self.canvas.grid(row=0, column=1)
        self.canvas.bind("<Button-1>", self.on_click)

        btns = tk.Frame(root)
        btns.pack(pady=10)
        tk.Button(btns, text="Новая игра", width=14, command=self.new_game).pack(side="left", padx=4)
        tk.Button(btns, text="⚙ Настройки", width=14, command=self.open_settings).pack(side="left", padx=4)

        root.bind("<Escape>", lambda e: (self.storm.clear(), self.video.stop()))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.apply_layout()
        self.new_game()
        self.root.after(100, self.poll_results)

    # ----- состояние настроек -----
    def effects_on(self):
        return not self.settings["normal"]

    def eval_on(self):
        return self.settings["eval"] and not self.settings["normal"]

    def apply_layout(self):
        if self.eval_on():
            self.bar.grid()
        else:
            self.bar.grid_remove()
            self.eval_label.config(text=" ")
            self.badge = None

    def new_game(self):
        self.storm.clear()
        self.video.stop()
        self.game_id += 1
        self.board = chess.Board()
        self.selected = None
        self.last = None
        self.busy = False
        self.badge = None
        self.bar_cp = 0
        self.update_status()
        self.draw()
        self.draw_bar()
        if self.eval_on() and self.ensure_analyzer():
            self.analyzer.submit({"kind": "pos", "fen": self.board.fen(), "game": self.game_id})

    def update_status(self):
        b = self.board
        if b.is_checkmate():
            return
        if b.is_game_over():
            self.status.config(text="Ничья")
        elif self.settings["self_play"]:
            self.status.config(text="Ход белых" if b.turn == chess.WHITE else "Ход чёрных")
        else:
            self.status.config(text="Ваш ход (белые)")

    # ----- отрисовка -----
    def draw(self):
        c = self.canvas
        c.delete("all")
        check_sq = self.board.king(self.board.turn) if self.board.is_check() else None
        targets = set()
        if self.selected is not None:
            targets = {m.to_square for m in self.board.legal_moves
                       if m.from_square == self.selected}
        show_last = self.effects_on()
        for rank in range(8):
            for file in range(8):
                sq = chess.square(file, 7 - rank)
                x, y = file * CELL, rank * CELL
                color = LIGHT if (file + rank) % 2 == 0 else DARK
                if show_last and self.last and sq in self.last:
                    color = HL_MOVE
                if sq == self.selected:
                    color = HL_SEL
                if sq == check_sq:
                    color = HL_CHECK
                c.create_rectangle(x, y, x + CELL, y + CELL, fill=color, outline="")
                piece = self.board.piece_at(sq)
                if piece:
                    c.create_text(x + CELL / 2, y + CELL / 2 + 1,
                                  text=GLYPHS[piece.symbol()],
                                  font=("Segoe UI Symbol", int(CELL * 0.68)), fill="black")
                if sq in targets:
                    c.create_oval(x + CELL * 0.38, y + CELL * 0.38,
                                  x + CELL * 0.62, y + CELL * 0.62,
                                  fill="#6b8e23", outline="")
        if self.badge and self.eval_on():
            sq, label = self.badge
            sym, col, _ = BADGES[label]
            x = chess.square_file(sq) * CELL + CELL - 11
            y = (7 - chess.square_rank(sq)) * CELL + 11
            c.create_oval(x - 10, y - 10, x + 10, y + 10, fill=col, outline="white", width=1)
            c.create_text(x, y, text=sym, fill="white", font=("Segoe UI", 8, "bold"))

    def draw_bar(self):
        b = self.bar
        b.delete("all")
        h = CELL * 8
        white = win_pct(self.bar_cp) / 100.0
        split = h * (1 - white)
        b.create_rectangle(0, 0, 28, split, fill="#403d39", outline="")
        b.create_rectangle(0, split, 28, h, fill="#ffffff", outline="")
        cp = self.bar_cp
        txt = "M" if abs(cp) >= 9000 else f"{abs(cp) / 100:.1f}"
        if cp >= 0:
            b.create_text(13, h - 10, text=txt, fill="#333", font=("Segoe UI", 7, "bold"))
        else:
            b.create_text(13, 10, text=txt, fill="#eee", font=("Segoe UI", 7, "bold"))

    # ----- ход игрока -----
    def human_turn(self):
        return self.settings["self_play"] or self.board.turn == chess.WHITE

    def on_click(self, e):
        if self.busy or self.board.is_game_over() or not self.human_turn():
            return
        file, rank = e.x // CELL, 7 - e.y // CELL
        if not (0 <= file < 8 and 0 <= rank < 8):
            return
        sq = chess.square(file, rank)
        piece = self.board.piece_at(sq)
        mine = piece is not None and piece.color == self.board.turn

        if self.selected is None:
            if mine:
                self.selected = sq
        else:
            move = chess.Move(self.selected, sq)
            sel_piece = self.board.piece_at(self.selected)
            if (sel_piece.piece_type == chess.PAWN
                    and chess.square_rank(sq) in (0, 7)):
                move.promotion = chess.QUEEN
            if move in self.board.legal_moves:
                self.make_move(move)
                return
            self.selected = sq if mine else None
        self.draw()

    def make_move(self, move):
        fen_before = self.board.fen()
        self.board.push(move)
        self.last = (move.from_square, move.to_square)
        self.selected = None
        self.badge = None
        if self.eval_on() and self.ensure_analyzer():
            self.analyzer.submit({"kind": "move", "fen": fen_before, "uci": move.uci(),
                                  "ply": len(self.board.move_stack), "game": self.game_id})
        self.draw()
        mate = self.board.is_checkmate()
        if self.effects_on() and not mate:
            self.storm.fire()                 # !! после хода
        if self.check_end():
            return
        self.update_status()
        if not self.settings["self_play"] and self.board.turn == chess.BLACK:
            self.busy = True
            self.status.config(text="Бот думает… (чёрные)")
            self.root.after(700, self.bot_turn)

    def bot_turn(self):
        if (self.settings["self_play"] or self.board.is_game_over()
                or self.board.turn != chess.BLACK):
            self.busy = False
            self.update_status()
            return
        move = easy_bot_move(self.board) if self.settings["easy"] else bot_move(self.board)
        self.busy = False
        self.make_move(move)

    def check_end(self):
        b = self.board
        if b.is_checkmate():
            if self.settings["self_play"]:
                who = "чёрных" if b.turn == chess.WHITE else "белых"
            else:
                who = "бота (чёрные)" if b.turn == chess.WHITE else "вас"
            self.status.config(text=f"Ход {who} — МАТ!")
            if self.effects_on():
                self.storm.clear()
                self.root.after(900, self.video.play)   # видео на повторе
            return True
        if b.is_game_over():
            self.status.config(text="Ничья")
            return True
        return False

    # ----- Stockfish -----
    def ensure_analyzer(self):
        if self.analyzer is not None and self.analyzer.is_alive():
            return True
        path = self.settings.get("stockfish_path") or find_stockfish()
        if not path or not os.path.exists(path):
            messagebox.showinfo("Stockfish",
                                "Не найден stockfish.exe.\nПоложите его рядом со скриптом "
                                "или укажите файл вручную.")
            path = filedialog.askopenfilename(
                title="Укажите stockfish.exe",
                filetypes=[("Stockfish", "*.exe"), ("Все файлы", "*.*")])
            if not path:
                self.disable_eval()
                return False
        self.settings["stockfish_path"] = path
        save_settings(self.settings)
        self.analyzer = Analyzer(path, self.results)
        self.analyzer.start()
        return True

    def disable_eval(self):
        self.settings["eval"] = False
        save_settings(self.settings)
        if "eval" in getattr(self, "vars", {}):
            self.vars["eval"].set(False)
        self.apply_layout()
        self.draw()

    def poll_results(self):
        try:
            while True:
                r = self.results.get_nowait()
                if r["kind"] == "error":
                    self.analyzer = None
                    self.settings["stockfish_path"] = ""
                    messagebox.showerror("Stockfish", f"Не удалось запустить Stockfish:\n{r['text']}")
                    self.disable_eval()
                    continue
                if r.get("game") != self.game_id or not self.eval_on():
                    continue
                if r["kind"] == "pos":
                    self.bar_cp = r["cp"]
                    self.draw_bar()
                elif r["kind"] == "move" and r["ply"] == len(self.board.move_stack):
                    self.bar_cp = r["cp"]
                    self.badge = (r["sq"], r["label"])
                    name = BADGES[r["label"]][2]
                    self.eval_label.config(text=f"{r['san']}: {name}")
                    self.draw_bar()
                    self.draw()
        except queue.Empty:
            pass
        self.root.after(100, self.poll_results)

    # ----- настройки -----
    def open_settings(self):
        if self.settings_win is not None:
            try:
                self.settings_win.lift()
                return
            except tk.TclError:
                self.settings_win = None
        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title("Настройки")
        win.resizable(False, False)
        win.transient(self.root)
        win.protocol("WM_DELETE_WINDOW", self._close_settings)
        items = [
            ("easy", "Лёгкий режим (бот играет очень слабо)"),
            ("self_play", "Игра с самим собой (ходы за обе стороны)"),
            ("normal", "Обычная игра (без значков, звуков, видео и отметок ходов)"),
            ("eval", "Оценка ходов (Stockfish: полоска и значки ходов)"),
        ]
        self.vars, self.checks = {}, {}
        for key, text in items:
            v = tk.BooleanVar(value=self.settings[key])
            cb = tk.Checkbutton(win, text=text, variable=v, anchor="w",
                                command=lambda k=key: self.on_setting(k))
            cb.pack(fill="x", padx=16, pady=5)
            self.vars[key], self.checks[key] = v, cb
        if self.settings["normal"]:
            self.checks["eval"].config(state="disabled")
        tk.Button(win, text="Закрыть", command=self._close_settings).pack(pady=(4, 12))

    def _close_settings(self):
        if self.settings_win is not None:
            try:
                self.settings_win.destroy()
            except tk.TclError:
                pass
        self.settings_win = None

    def on_setting(self, key):
        self.settings[key] = self.vars[key].get()
        if key == "normal":
            if self.settings["normal"]:
                self.settings["eval"] = False
                self.vars["eval"].set(False)
                self.checks["eval"].config(state="disabled")
                self.storm.clear()
                self.video.stop()
                stop_sound()
            else:
                self.checks["eval"].config(state="normal")
        if key == "eval" and self.settings["eval"]:
            if not self.ensure_analyzer():
                return
            self.analyzer.submit({"kind": "pos", "fen": self.board.fen(), "game": self.game_id})
        if key == "self_play":
            if (not self.settings["self_play"] and not self.board.is_game_over()
                    and self.board.turn == chess.BLACK and not self.busy):
                self.busy = True
                self.status.config(text="Бот думает… (чёрные)")
                self.root.after(500, self.bot_turn)
            else:
                self.update_status()
        save_settings(self.settings)
        self.apply_layout()
        self.draw()
        self.draw_bar()

    def on_close(self):
        self.video.stop()
        self.storm.clear()
        if self.analyzer is not None:
            self.analyzer.stop()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    ChessApp(root)
    root.mainloop()
