# -*- coding: utf-8 -*-
"""
VibeChess — шахматы с настроением.

 * сложность бота — плавный ползунок: от «Очень лёгкий» до «Гроссмейстер» (Stockfish)
 * анализ Stockfish: полоска оценки, значки ходов, стрелка лучшего хода
 * «крики» Brilliant и значки !! — отдельная настройка (по умолчанию ВЫКЛ):
   звук / значки отдельно, для белых / чёрных / обеих сторон, каждый ход или только блестящие
 * видео на мате (отдельная галочка)
 * список ходов справа (Be2, Nf3 ...), тёмная тема, несколько цветов доски
 * плавное скольжение фигур, отмена хода, копирование PGN

Установка:
    pip install python-chess pillow opencv-python pygame imageio-ffmpeg
Рядом со скриптом: brilliant.wav, video.mp4, stockfish.exe (или путь в Настройках).
"""
import glob
import hashlib
import json
import math
import os
import queue
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk
import cv2

import chess
import chess.engine
import chess.pgn

APP_NAME = "VibeChess"
HERE = os.path.dirname(os.path.abspath(__file__))


def resource_path(rel_path):
    """Возвращает путь к ресурсу рядом со скриптом или внутри onefile-сборки."""
    if getattr(sys, "frozen", False):
        return os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)), rel_path)
    return os.path.join(HERE, rel_path)


# В onefile ресурсы распаковываются во временный _MEIPASS, а настройки
# должны жить рядом с exe и переживать удаление временной папки.
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
    SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")
    _bundled_settings = resource_path("settings.json")
    if not os.path.exists(SETTINGS_FILE) and os.path.exists(_bundled_settings):
        try:
            shutil.copyfile(_bundled_settings, SETTINGS_FILE)
        except OSError:
            pass
else:
    APP_DIR = HERE
    SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")

WAV = resource_path("brilliant.wav")
VIDEO_NAME = "video.mp4"            # если нет — берётся первый видеофайл рядом
MATE_VIDEO_VOLUME = 100             # громкость VLC (100 = максимум без искажений)

# ---------- внешний вид ----------
CELL = 64
HL_MOVE, HL_CHECK, HL_SEL = "#cdd26a", "#e8584f", "#9ccc65"
ARROW_COLOR = "#ff8a1f"
BRILLIANT = "#1fa9c1"
ICONS_PER_MOVE = 40
ICON_LIFETIME = 1.9                 # секунды

THEMES = {
    "light": dict(bg="#f3f1ec", panel="#ffffff", fg="#222222", muted="#7a7a7a",
                  btn="#e4e0d8", btn_hover="#d6d1c5", border="#c9c3b6",
                  accent="#4f86f7", track="#d9d5cb", shadow="#bdb8ab"),
    "dark": dict(bg="#1e1f24", panel="#2a2c33", fg="#e8e8ea", muted="#9a9ca5",
                 btn="#383b45", btn_hover="#474b59", border="#3d4049",
                 accent="#6c8cff", track="#3a3d47", shadow="#121317"),
}

# цвета доски: ключ -> (название, светлая, тёмная)
BOARD_THEMES = {
    "classic": ("Классика", "#f7e7c6", "#d19a66"),
    "green":   ("Зелёная", "#eeeed2", "#769656"),
    "blue":    ("Синяя", "#dee3e6", "#8ca2ad"),
    "purple":  ("Фиолетовая", "#ece4f7", "#9b82c9"),
    "rose":    ("Розовая", "#fbe4e8", "#d98ca0"),
    "night":   ("Ночная", "#aab4cf", "#4f5b82"),
}

SOLID = {"p": "♟", "n": "♞", "b": "♝", "r": "♜", "q": "♛", "k": "♚"}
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
# суффиксы в списке ходов (только «громкие» оценки)
SUFFIX = {"brilliant": "!!", "excellent": "!", "inaccuracy": "?!", "mistake": "?", "blunder": "??"}

# уровни сложности
LEVELS = [
    dict(name="Очень лёгкий", elo="≈ 400",   kind="random"),
    dict(name="Лёгкий",       elo="≈ 800",   skill=0,  depth=1,    time=0.03),
    dict(name="Средний",      elo="≈ 1300",  skill=5,  depth=4,    time=0.10),
    dict(name="Сильный",      elo="≈ 1800",  skill=11, depth=8,    time=0.25),
    dict(name="Эксперт",      elo="≈ 2400",  skill=17, depth=14,   time=0.60),
    dict(name="Гроссмейстер", elo="3000+",   skill=20, depth=None, time=1.50),
]
LEVEL_COLORS = ["#43b581", "#a5c93a", "#f2b134", "#ee6c4d", "#c1121f", "#7b2cbf"]

TRAINERS = [
    {"name": "Магнус Карлсен", "tag": "позиционное давление", "color": "#5b7cfa"},
    {"name": "Хикару Накамура", "tag": "тактика и темп", "color": "#e45d8b"},
    {"name": "Классический Наставник", "tag": "база и понимание", "color": "#4c9b78"},
]

ANALYSIS_TIME = 0.25
ANALYSIS_DEPTH = 18

DEFAULT_SETTINGS = {
    "level": 2,
    "self_play": False,
    "slide_anim": True,
    "dark": False,
    "board_theme": "classic",
    "stockfish_path": "",
    "eval": False,            # полоска + значки ходов
    "show_best": False,       # стрелка лучшего хода
    "fx_enabled": False,      # крики и !! (по умолчанию выключено)
    "fx_sound": True,
    "fx_icons": True,
    "fx_sides": "both",       # white / black / both
    "fx_mode": "every",       # every / brilliant
    "mate_video": True,
    "trainer": 0,
}


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if raw.get("easy"):                      # миграция со старой версии
            raw.setdefault("level", 0)
        for k, v in raw.items():
            if k in DEFAULT_SETTINGS:
                s[k] = v
    except Exception:
        pass
    s["level"] = max(0, min(len(LEVELS) - 1, int(s.get("level", 2))))
    s["trainer"] = max(0, min(len(TRAINERS) - 1, int(s.get("trainer", 0))))
    if s["board_theme"] not in BOARD_THEMES:
        s["board_theme"] = "classic"
    return s


def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(s, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------- цвет ----------
def hex_to_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def lerp_color(a, b, t):
    ra, rb = hex_to_rgb(a), hex_to_rgb(b)
    return "#%02x%02x%02x" % tuple(int(ra[i] + (rb[i] - ra[i]) * t) for i in range(3))


def level_color(pos):
    n = len(LEVEL_COLORS) - 1
    pos = max(0.0, min(float(n), pos))
    i = min(int(pos), n - 1)
    return lerp_color(LEVEL_COLORS[i], LEVEL_COLORS[i + 1], pos - i)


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
            ctypes.windll.user32.keybd_event(0xAF, 0, 0, 0)
            ctypes.windll.user32.keybd_event(0xAF, 0, 2, 0)
    except Exception:
        pass


# ---------- видео на мате ----------
def find_video():
    pref = resource_path(VIDEO_NAME)
    if os.path.exists(pref):
        return pref
    search_dir = os.path.dirname(pref)
    for ext in ("*.mp4", "*.mkv", "*.webm", "*.avi", "*.mov"):
        files = glob.glob(os.path.join(search_dir, ext))
        if files:
            return files[0]
    return None


class MateVideo:
    """Встроенный видеоплеер на OpenCV + pygame.

    OpenCV декодирует только кадры, а pygame воспроизводит отдельно извлечённую
    аудиодорожку. В отличие от повторного создания MediaPlayer/SDL-плеера,
    каждый запуск использует обычный VideoCapture с перемоткой к первому кадру,
    поэтому повторное видео не вызывает Access Violation в ffpyplayer.
    """
    def __init__(self, root, canvas, on_stop=None):
        self.root, self.canvas, self.on_stop = root, canvas, on_stop
        self.cap = None
        self.pygame = None
        self.audio_path = None
        self.job = None
        self.started = 0.0
        self.photo = None
        self.active = False
        self.overlay_visible = False
        self._last_delay = 15
        self._fps = 30.0
        self._frame_index = -1
        self._video_path = None
        for ev in ("<Button-1>", "<Key>"):
            canvas.bind(ev, lambda _e: self.stop(), add="+")

    def _audio_cache_path(self, path):
        stat = os.stat(path)
        key = hashlib.sha1(f"{os.path.abspath(path)}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")).hexdigest()[:20]
        return os.path.join(tempfile.gettempdir(), f"VibeChess-{key}.wav")

    def _prepare_audio(self, path):
        """Извлекает аудио один раз во временный WAV для pygame."""
        target = self._audio_cache_path(path)
        if not os.path.exists(target) or os.path.getsize(target) == 0:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            cmd = [ffmpeg, "-y", "-i", os.path.abspath(path), "-vn",
                   "-acodec", "pcm_s16le", "-ar", "44100", "-ac", "2", target]
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
            result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    creationflags=flags, timeout=120)
            if result.returncode != 0 or not os.path.exists(target):
                detail = result.stderr.decode("utf-8", errors="replace")[-500:]
                raise RuntimeError(f"Не удалось извлечь аудиодорожку: {detail}")
        return target

    def _ensure_audio(self, path):
        if self.pygame is None:
            import pygame
            self.pygame = pygame
            if not pygame.mixer.get_init():
                pygame.mixer.init()
        target = self._prepare_audio(path)
        if self.audio_path != target:
            self.audio_path = target
            self.pygame.mixer.music.load(self.audio_path)

    def play(self):
        self.stop(notify=False)
        path = find_video()
        if not path:
            messagebox.showinfo("Мат!", "Положите video.mp4 рядом со скриптом.")
            return
        try:
            if self.cap is None or self._video_path != path or not self.cap.isOpened():
                if self.cap is not None:
                    self.cap.release()
                self.cap = cv2.VideoCapture(os.path.abspath(path))
                self._video_path = path
                self._fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
            if not self.cap.isOpened():
                raise RuntimeError("OpenCV не смог открыть видеофайл")
            self._ensure_audio(path)
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            self._frame_index = -1
            self.pygame.mixer.music.stop()
            self.pygame.mixer.music.set_volume(1.0)
            self.pygame.mixer.music.play()
        except Exception as exc:
            self.active = False
            messagebox.showerror("Видео", f"Не удалось запустить video.mp4:\n{exc}")
            return
        self.active = True
        self.started = time.perf_counter()
        self.overlay_visible = False
        self.canvas.focus_set()
        self._tick()

    def _fit_image(self, image):
        """Максимально увеличивает кадр в Canvas, не искажая пропорции."""
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        iw, ih = image.size
        scale = min(cw / iw, ch / ih)
        size = (max(1, int(iw * scale)), max(1, int(ih * scale)))
        return image.resize(size, Image.Resampling.LANCZOS), cw, ch

    def _tick(self):
        if not self.active or self.cap is None:
            return
        try:
            audio_pos = self.pygame.mixer.music.get_pos() / 1000.0
            elapsed = audio_pos if audio_pos >= 0 else time.perf_counter() - self.started
            target = max(0, int(elapsed * self._fps))
            if target <= self._frame_index:
                self.job = self.root.after(5, self._tick)
                return
            if target > self._frame_index + 3:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                self._frame_index = target - 1
            ok, frame = self.cap.read()
            if not ok:
                self.stop()
                return
            self._frame_index += 1
            image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
            image, cw, ch = self._fit_image(image)
            self.photo = ImageTk.PhotoImage(image)
            self.canvas.delete("all")
            self.canvas.configure(bg="black")
            self.canvas.create_image(cw // 2, ch // 2, image=self.photo, anchor="center")
            self._last_delay = max(1, min(40, int(1000 / self._fps)))
            if time.perf_counter() - self.started >= 3.0:
                self.overlay_visible = True
            if self.overlay_visible:
                text = "Нажмите любую клавишу для пропуска"
                pad, tw = 12, 240
                self.canvas.create_rectangle(cw - tw - pad, ch - 42, cw - pad, ch - 10,
                                             fill="#111827", outline="")
                self.canvas.create_text(cw - tw / 2 - pad, ch - 26, text=text,
                                        fill="white", font=("Segoe UI", 9))
            self.job = self.root.after(self._last_delay, self._tick)
        except Exception:
            self.stop()

    def stop(self, notify=True):
        was_active = self.active
        self.active = False
        if self.job is not None:
            try:
                self.root.after_cancel(self.job)
            except tk.TclError:
                pass
            self.job = None
        if self.pygame is not None:
            try:
                self.pygame.mixer.music.stop()
            except Exception:
                pass
        self.photo = None
        self.overlay_visible = False
        if was_active:
            self.canvas.delete("all")
            if notify and self.on_stop:
                self.on_stop()

    def close(self):
        """Финальное освобождение ресурсов только при закрытии приложения."""
        self.stop(notify=False)
        if self.cap is not None:
            try:
                self.cap.release()
            except Exception:
                pass
            self.cap = None
        if self.pygame is not None:
            try:
                self.pygame.mixer.quit()
            except Exception:
                pass
            self.pygame = None


# ---------- встроенный бот (запасной вариант без Stockfish) ----------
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


def _order(board, moves):
    def key(m):
        if board.is_capture(m):
            victim = board.piece_at(m.to_square)
            v = VALUES[victim.piece_type] if victim else 100
            return -v
        return 0
    return sorted(moves, key=key)


def search(board, depth, alpha, beta):
    if depth == 0 or board.is_game_over():
        return evaluate(board)
    moves = _order(board, list(board.legal_moves))
    if board.turn == chess.WHITE:
        best = -10 ** 9
        for m in moves:
            board.push(m)
            best = max(best, search(board, depth - 1, alpha, beta))
            board.pop()
            alpha = max(alpha, best)
            if beta <= alpha:
                break
        return best
    best = 10 ** 9
    for m in moves:
        board.push(m)
        best = min(best, search(board, depth - 1, alpha, beta))
        board.pop()
        beta = min(beta, best)
        if beta <= alpha:
            break
    return best


def builtin_bot_move(board, depth):
    moves = list(board.legal_moves)
    random.shuffle(moves)
    moves = _order(board, moves)
    maximize = board.turn == chess.WHITE
    best_m, best_s = None, (-10 ** 9 if maximize else 10 ** 9)
    alpha, beta = -10 ** 9, 10 ** 9
    for m in moves:
        board.push(m)
        s = search(board, depth - 1, alpha, beta)
        board.pop()
        if maximize and s > best_s:
            best_m, best_s = m, s
            alpha = max(alpha, s)
        elif not maximize and s < best_s:
            best_m, best_s = m, s
            beta = min(beta, s)
    return best_m or moves[0]


def random_bot_move(board):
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
    """Грубая эвристика: жертва фигуры при почти идеальном ходе, без проигрыша."""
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


# ---------- Stockfish ----------
def find_stockfish():
    pats = [os.path.join(HERE, "stockfish*.exe"),
            os.path.join(HERE, "stockfish", "*.exe"),
            os.path.join(HERE, "stockfish", "**", "stockfish*.exe"),
            os.path.join(HERE, "stockfish*", "stockfish*.exe"),
            os.path.join(HERE, "stockfish")]
    for p in pats:
        for f in glob.glob(p, recursive=True):
            if os.path.isfile(f):
                return f
    return shutil.which("stockfish")


def open_engine(path, threads, hash_mb, analyse=False):
    kw = {}
    if sys.platform.startswith("win"):
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)   # без чёрного окна
    engine = chess.engine.SimpleEngine.popen_uci(path, **kw)
    cfg = {}
    if "Threads" in engine.options:
        cfg["Threads"] = threads
    if "Hash" in engine.options:
        cfg["Hash"] = hash_mb
    if analyse and "UCI_AnalyseMode" in engine.options:
        cfg["UCI_AnalyseMode"] = True
    if cfg:
        try:
            engine.configure(cfg)
        except Exception:
            pass
    return engine


CPUS = os.cpu_count() or 2


class Analyzer(threading.Thread):
    """Фоновый поток со Stockfish: одна позиция анализируется ОДИН раз (кэш),
    результат «после хода» сразу становится «до хода» для следующего."""
    def __init__(self, path, results, get_epoch):
        super().__init__(daemon=True)
        self.path = path
        self.results = results
        self.get_epoch = get_epoch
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
            info = engine.analyse(board, chess.engine.Limit(time=ANALYSIS_TIME, depth=ANALYSIS_DEPTH))
            cp = info["score"].white().score(mate_score=10000)
            pv = info.get("pv") or [None]
            res = (cp, pv[0].uci() if pv[0] else None)
        if len(self.cache) > 3000:
            self.cache.clear()
        self.cache[key] = res
        return res

    def run(self):
        try:
            engine = open_engine(self.path, max(1, min(4, CPUS // 2)), 128, analyse=True)
        except Exception as e:
            self.results.put({"kind": "error", "text": str(e)})
            return
        try:
            while True:
                job = self.q.get()
                if job is None:
                    break
                if job["epoch"] != self.get_epoch():
                    continue                                   # устаревшая задача
                try:
                    before = chess.Board(job["fen"])
                    if job["kind"] == "pos":
                        cp, best = self._eval(engine, before)
                        self.results.put({"kind": "pos", "epoch": job["epoch"], "fen": job["fen"],
                                          "cp": cp, "best": best})
                        continue
                    move = chess.Move.from_uci(job["uci"])
                    san = before.san(move)
                    cp_b, best_b = self._eval(engine, before)
                    after = before.copy()
                    after.push(move)
                    cp_a, best_a = self._eval(engine, after)
                    best_move = chess.Move.from_uci(best_b) if best_b else None
                    label, loss = classify(before, move, cp_b, cp_a, best_move, job["ply"])
                    self.results.put({"kind": "move", "epoch": job["epoch"], "ply": job["ply"],
                                      "sq": move.to_square, "label": label, "san": san,
                                      "color": before.turn, "loss": loss, "cp": cp_a, "best": best_a})
                except chess.engine.EngineTerminatedError as e:
                    self.results.put({"kind": "error", "text": f"Stockfish завершился: {e}"})
                    return
                except Exception:
                    traceback.print_exc()
                    continue
        finally:
            try:
                engine.quit()
            except Exception:
                pass


class BotWorker(threading.Thread):
    """Бот на Stockfish с ограничением силы под выбранный уровень."""
    def __init__(self, path, results):
        super().__init__(daemon=True)
        self.path = path
        self.results = results
        self.q = queue.Queue()

    def submit(self, job):
        self.q.put(job)

    def stop(self):
        self.q.put(None)

    def run(self):
        try:
            engine = open_engine(self.path, max(1, min(4, CPUS // 2)), 64)
        except Exception as e:
            self.results.put({"kind": "bot_error", "text": str(e)})
            return
        skill_set = None
        try:
            while True:
                job = self.q.get()
                if job is None:
                    break
                try:
                    lv = LEVELS[job["level"]]
                    if skill_set != lv["skill"] and "Skill Level" in engine.options:
                        engine.configure({"Skill Level": lv["skill"]})
                        skill_set = lv["skill"]
                    board = chess.Board(job["fen"])
                    res = engine.play(board, chess.engine.Limit(time=lv["time"], depth=lv["depth"]))
                    self.results.put({"kind": "bot", "epoch": job["epoch"], "fen": job["fen"],
                                      "uci": res.move.uci()})
                except chess.engine.EngineTerminatedError as e:
                    self.results.put({"kind": "bot_error", "text": str(e)})
                    return
                except Exception:
                    traceback.print_exc()
                    self.results.put({"kind": "bot_error", "text": "ошибка движка"})
                    return
        finally:
            try:
                engine.quit()
            except Exception:
                pass


# ---------- значки !! на весь экран (одно прозрачное окно, с анимацией) ----------
def ease_out_back(t):
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


class BrilliantStorm:
    KEY = "#010203"

    def __init__(self, root):
        self.root = root
        self.win = None
        self.canvas = None
        self.icons = []
        self.job = None
        self.t0 = 0.0

    def _ensure(self):
        if self.win is not None:
            return True
        try:
            w = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            w.configure(bg=self.KEY)
            w.attributes("-transparentcolor", self.KEY)     # только Windows
        except tk.TclError:
            try:
                w.destroy()
            except Exception:
                pass
            return False
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w.geometry(f"{sw}x{sh}+0+0")
        self.canvas = tk.Canvas(w, bg=self.KEY, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.win = w
        return True

    def fire(self, sound=True, icons=True):
        if sound:
            play_sound()
        if not icons or not self._ensure():
            return
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        cols = 8
        rows = max(4, int(cols * sh / sw) + 1)
        base = max(sw / cols, sh / rows) * 1.05
        spots = [(c * sw / cols + sw / cols / 2 + random.randint(-20, 20),
                  r * sh / rows + sh / rows / 2 + random.randint(-20, 20))
                 for r in range(rows) for c in range(cols)]
        random.shuffle(spots)
        self.icons = [dict(x=x, y=y, size=base * random.uniform(0.8, 1.3), delay=i * 0.018)
                      for i, (x, y) in enumerate(spots[:ICONS_PER_MOVE])]
        self.t0 = time.time()
        if self.job is None:
            self._tick()

    def _scale(self, age):
        if age < 0.25:
            return max(0.0, ease_out_back(age / 0.25))
        out = ICON_LIFETIME - 0.35
        if age > out:
            t = min(1.0, (age - out) / 0.35)
            return max(0.0, 1 - t * t)
        return 1.0

    def _tick(self):
        self.job = None
        if self.canvas is None:
            return
        now = time.time() - self.t0
        c = self.canvas
        try:
            c.delete("all")
            alive = False
            for ic in self.icons:
                age = now - ic["delay"]
                if age < 0:
                    alive = True
                    continue
                if age > ICON_LIFETIME:
                    continue
                alive = True
                self._draw_icon(c, ic["x"], ic["y"], ic["size"] * self._scale(age))
        except tk.TclError:
            return
        if alive:
            self.job = self.root.after(33, self._tick)
        else:
            self.clear()

    @staticmethod
    def _draw_icon(c, x, y, size):
        if size < 2:
            return
        r = size / 2
        c.create_oval(x - r, y - r, x + r, y + r, fill=BRILLIANT, outline="")
        bw, bh, sq = size * 0.15, size * 0.40, size * 0.12
        for dx in (-0.14, 0.14):
            cx = x + size * dx
            top = y - r + size * 0.20
            c.create_rectangle(cx - bw / 2, top, cx + bw / 2, top + bh, fill="white", outline="white")
            cy = y - r + size * 0.70
            c.create_rectangle(cx - sq / 2, cy - sq / 2, cx + sq / 2, cy + sq / 2,
                               fill="white", outline="white")

    def clear(self):
        if self.job is not None:
            try:
                self.root.after_cancel(self.job)
            except Exception:
                pass
            self.job = None
        self.icons = []
        if self.win is not None:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
        self.win = None
        self.canvas = None


# ---------- виджеты настроек ----------
class DifficultySlider(tk.Canvas):
    """Ползунок сложности с плавной анимацией (ручка «догоняет» курсор)."""
    def __init__(self, master, value, on_change, theme, width=380):
        super().__init__(master, width=width, height=118, highlightthickness=0, bd=0, cursor="hand2")
        self.n = len(LEVELS)
        self.value = value
        self.pos = float(value)
        self.grab = 0.0
        self.grabbing = False
        self.on_change = on_change
        self.T = theme
        self.w = width
        self.x0, self.x1, self.ty = 34, width - 34, 52
        self._anim = None
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._drag)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Destroy>", self._destroy)
        self._render()

    def retheme(self, theme):
        self.T = theme
        self._render()

    def _destroy(self, _e):
        if self._anim is not None:
            try:
                self.after_cancel(self._anim)
            except Exception:
                pass
            self._anim = None

    def _x(self, p):
        return self.x0 + (self.x1 - self.x0) * p / (self.n - 1)

    def _set_from_x(self, x):
        v = round((x - self.x0) / (self.x1 - self.x0) * (self.n - 1))
        v = max(0, min(self.n - 1, v))
        if v != self.value:
            self.value = v
            self.on_change(v)
        self._kick()

    def _press(self, e):
        self.grabbing = True
        self._set_from_x(e.x)

    def _drag(self, e):
        self._set_from_x(e.x)

    def _release(self, _e):
        self.grabbing = False
        self._kick()

    def _kick(self):
        if self._anim is None:
            self._tick()

    def _tick(self):
        d = self.value - self.pos
        g = (1.0 if self.grabbing else 0.0) - self.grab
        self.pos += d * 0.2
        self.grab += g * 0.3
        done = abs(d) < 0.004 and abs(g) < 0.01
        if done:
            self.pos, self.grab = float(self.value), (1.0 if self.grabbing else 0.0)
        try:
            self._render()
        except tk.TclError:
            return
        self._anim = None if done else self.after(16, self._tick)

    def _render(self):
        c, T = self, self.T
        c.delete("all")
        c.configure(bg=T["bg"])
        y = self.ty
        col = level_color(self.pos)
        c.create_text(8, 10, text=LEVELS[0]["name"], anchor="w", fill=T["muted"], font=("Segoe UI", 9))
        c.create_text(self.w - 8, 10, text=LEVELS[-1]["name"], anchor="e", fill=T["muted"], font=("Segoe UI", 9))
        c.create_line(self.x0, y, self.x1, y, width=12, capstyle="round", fill=T["track"])
        xp = self._x(self.pos)
        if xp > self.x0 + 0.5:
            c.create_line(self.x0, y, xp, y, width=12, capstyle="round", fill=col)
        for i in range(self.n):
            x = self._x(i)
            c.create_oval(x - 4, y - 4, x + 4, y + 4,
                          fill="#ffffff" if i <= self.pos + 0.01 else T["muted"], outline="")
        r = 14 + 3 * self.grab
        xk = self._x(self.pos)
        c.create_oval(xk - r, y - r + 3, xk + r, y + r + 3, fill=T["shadow"], outline="")
        c.create_oval(xk - r, y - r, xk + r, y + r, fill="#ffffff", outline=col, width=5)
        c.create_text(self.w / 2, 88, text=LEVELS[self.value]["name"], fill=col, font=("Segoe UI", 15, "bold"))
        c.create_text(self.w / 2, 108, text="Elo " + LEVELS[self.value]["elo"], fill=T["muted"], font=("Segoe UI", 9))


class TrainerSlider(DifficultySlider):
    """Тот же Canvas-паттерн, что и DifficultySlider, для выбора тренера."""
    def __init__(self, master, value, on_change, theme, width=380):
        self.trainer_n = len(TRAINERS)
        super().__init__(master, value, on_change, theme, width)
        self.n = self.trainer_n
        self._render()

    def _render(self):
        c, T = self, self.T
        c.delete("all")
        c.configure(bg=T["bg"])
        y = self.ty
        xp = self._x(self.pos)
        col = TRAINERS[self.value]["color"]
        c.create_text(8, 10, text=TRAINERS[0]["name"], anchor="w", fill=T["muted"], font=("Segoe UI", 9))
        c.create_text(self.w - 8, 10, text=TRAINERS[-1]["name"], anchor="e", fill=T["muted"], font=("Segoe UI", 9))
        c.create_line(self.x0, y, self.x1, y, width=12, capstyle="round", fill=T["track"])
        if xp > self.x0 + 0.5:
            c.create_line(self.x0, y, xp, y, width=12, capstyle="round", fill=col)
        for i in range(self.n):
            x = self._x(i)
            c.create_oval(x - 4, y - 4, x + 4, y + 4,
                          fill="#ffffff" if i <= self.pos + 0.01 else T["muted"], outline="")
        r = 14 + 3 * self.grab
        xk = self._x(self.pos)
        c.create_oval(xk - r, y - r + 3, xk + r, y + r + 3, fill=T["shadow"], outline="")
        c.create_oval(xk - r, y - r, xk + r, y + r, fill="#ffffff", outline=col, width=5)
        c.create_text(self.w / 2, 88, text=TRAINERS[self.value]["name"], fill=col,
                      font=("Segoe UI", 14, "bold"))
        c.create_text(self.w / 2, 108, text=TRAINERS[self.value]["tag"], fill=T["muted"],
                      font=("Segoe UI", 9))


class Swatches(tk.Canvas):
    CW, CH = 116, 100

    def __init__(self, master, current, on_pick, theme):
        super().__init__(master, width=self.CW * 3, height=self.CH * 2, highlightthickness=0, bd=0,
                         cursor="hand2")
        self.current, self.on_pick, self.T = current, on_pick, theme
        self.keys = list(BOARD_THEMES.keys())
        self.bind("<Button-1>", self._click)
        self._render()

    def retheme(self, theme):
        self.T = theme
        self._render()

    def _click(self, e):
        idx = (e.y // self.CH) * 3 + (e.x // self.CW)
        if 0 <= idx < len(self.keys):
            self.current = self.keys[idx]
            self.on_pick(self.current)
            self._render()

    def _render(self):
        c, T = self, self.T
        c.delete("all")
        c.configure(bg=T["bg"])
        for i, key in enumerate(self.keys):
            name, light, dark = BOARD_THEMES[key]
            x0, y0 = (i % 3) * self.CW + 14, (i // 3) * self.CH + 6
            sel = key == self.current
            if sel:
                c.create_rectangle(x0 - 5, y0 - 5, x0 + 2 * 34 + 5, y0 + 2 * 34 + 5,
                                   outline=T["accent"], width=3)
            for r in range(2):
                for f in range(2):
                    c.create_rectangle(x0 + f * 34, y0 + r * 34, x0 + f * 34 + 34, y0 + r * 34 + 34,
                                       fill=light if (r + f) % 2 == 0 else dark, outline="")
            c.create_text(x0 + 34, y0 + 84, text=name, fill=T["fg"] if sel else T["muted"],
                          font=("Segoe UI", 9, "bold" if sel else "normal"))


# ---------- приложение ----------
class ChessApp:
    def __init__(self, root):
        self.root = root
        root.title(APP_NAME)
        root.resizable(False, False)
        self.settings = load_settings()
        self.storm = BrilliantStorm(root)
        self.video = None
        self.results = queue.Queue()
        self.analyzer = None
        self.bot_worker = None
        self.sf_bot_broken = False
        self.settings_win = None
        self.vars, self.fx_widgets, self.themed = {}, [], []
        self.settings_controls = {}
        self.epoch = 0
        self.board = chess.Board()
        self.selected = self.last = None
        self.busy = self.animating = False
        self.anim = None
        self.badge, self.badge_text = None, ""
        self.best_uci = None
        self.labels = {}
        self.coach_comment = "Сделайте ход — разберём его вместе."
        self.coach_name = tk.StringVar(value=TRAINERS[self.settings["trainer"]]["name"])
        self._hint_button = None
        self.bar_cp = self.bar_disp = 0.0
        self._bar_job = None
        self._last_draw_key = None

        self.style = ttk.Style()
        self.style.theme_use("clam")

        top = ttk.Frame(root)
        top.pack(fill="x", padx=16, pady=(12, 0))
        ttk.Label(top, text="♞ VibeChess", style="Title.TLabel").pack(side="left")
        self.status = ttk.Label(root, text="", style="Status.TLabel")
        self.status.pack(pady=(6, 0))
        self.eval_label = ttk.Label(root, text=" ", style="Sub.TLabel")
        self.eval_label.pack(pady=(0, 4))

        mid = ttk.Frame(root)
        mid.pack(padx=16)
        size = CELL * 8
        self.bar = tk.Canvas(mid, width=26, height=size, highlightthickness=1)
        self.bar.grid(row=0, column=0, padx=(0, 8))
        self.canvas = tk.Canvas(mid, width=size, height=size, highlightthickness=1)
        self.canvas.grid(row=0, column=1)
        self.canvas.bind("<Button-1>", self.on_click)
        self.video = MateVideo(root, self.canvas, self._video_finished)
        root.bind("<F12>", lambda _e: self.video.play())
        root.bind("<Key>", lambda _e: self.video.active and self.video.stop(), add="+")

        right = ttk.Frame(mid)
        right.grid(row=0, column=2, padx=(12, 0), sticky="ns")
        coach = ttk.Frame(right, style="Card.TFrame", width=220)
        coach.pack(fill="x", pady=(0, 12))
        ttk.Label(coach, textvariable=self.coach_name, style="H.TLabel").pack(anchor="w", padx=12, pady=(10, 2))
        self.coach_label = ttk.Label(coach, text=self.coach_comment, style="Sub.TLabel",
                                     wraplength=196, justify="left")
        self.coach_label.pack(anchor="w", padx=12, pady=(0, 8))
        self._hint_button = ttk.Button(coach, text="Подсказка", command=self.show_hint)
        self._hint_button.pack(anchor="w", padx=12, pady=(0, 10))
        ttk.Label(right, text="Ходы", style="H.TLabel").pack(anchor="w", pady=(0, 4))
        wrap = ttk.Frame(right)
        wrap.pack(fill="both", expand=True)
        self.moves = ttk.Treeview(wrap, columns=("n", "w", "b"), show="headings",
                                  height=18, selectmode="none")
        for col, text, w in (("n", "№", 38), ("w", "Белые", 82), ("b", "Чёрные", 82)):
            self.moves.heading(col, text=text)
            self.moves.column(col, width=w, anchor="center" if col == "n" else "w", stretch=False)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.moves.yview)
        self.moves.configure(yscrollcommand=sb.set)
        self.moves.pack(side="left", fill="y")
        sb.pack(side="left", fill="y")

        btns = ttk.Frame(root)
        btns.pack(pady=12)
        ttk.Button(btns, text="Новая игра", width=14, command=self.new_game).pack(side="left", padx=4)
        ttk.Button(btns, text="↶ Отменить ход", width=15, command=self.undo).pack(side="left", padx=4)
        ttk.Button(btns, text="Копировать PGN", width=15, command=self.copy_pgn).pack(side="left", padx=4)
        ttk.Button(btns, text="⚙ Настройки", width=14, command=self.open_settings).pack(side="left", padx=4)

        root.bind("<Escape>", lambda e: (self.storm.clear(), self.video.stop(), stop_sound()))
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.T = THEMES["light"]
        self.apply_theme()
        self.apply_layout()
        self.new_game()
        self.root.after(50, self.poll_results)

    # ----- тема -----
    def apply_theme(self):
        T = THEMES["dark" if self.settings["dark"] else "light"]
        self.T = T
        st = self.style
        st.configure(".", background=T["bg"], foreground=T["fg"], fieldbackground=T["panel"],
                     bordercolor=T["border"], font=("Segoe UI", 10))
        st.configure("TFrame", background=T["bg"])
        st.configure("Card.TFrame", background=T["panel"])
        st.configure("TLabel", background=T["bg"], foreground=T["fg"])
        st.configure("Title.TLabel", font=("Segoe UI", 20, "bold"), foreground=T["accent"])
        st.configure("Status.TLabel", font=("Segoe UI", 12, "bold"))
        st.configure("Sub.TLabel", font=("Segoe UI", 10), foreground=T["muted"])
        st.configure("H.TLabel", font=("Segoe UI", 11, "bold"))
        st.configure("TButton", background=T["btn"], foreground=T["fg"], bordercolor=T["border"],
                     focuscolor=T["btn"], padding=(10, 6), relief="flat")
        st.map("TButton", background=[("active", T["btn_hover"]), ("pressed", T["btn_hover"])])
        st.configure("TCheckbutton", background=T["bg"], foreground=T["fg"], focuscolor=T["bg"],
                     indicatorbackground=T["panel"], indicatorforeground=T["fg"])
        st.map("TCheckbutton", background=[("active", T["bg"])],
               foreground=[("disabled", T["muted"])],
               indicatorbackground=[("selected", T["accent"]), ("disabled", T["track"])],
               indicatorcolor=[("selected", T["accent"])])
        st.configure("TRadiobutton", background=T["bg"], foreground=T["fg"], focuscolor=T["bg"],
                     indicatorbackground=T["panel"], indicatorforeground=T["fg"])
        st.map("TRadiobutton", background=[("active", T["bg"])],
               foreground=[("disabled", T["muted"])],
               indicatorbackground=[("selected", T["accent"]), ("disabled", T["track"])],
               indicatorcolor=[("selected", T["accent"])])
        st.configure("TNotebook", background=T["bg"], borderwidth=0)
        st.configure("TNotebook.Tab", background=T["btn"], foreground=T["fg"], padding=(14, 7))
        st.map("TNotebook.Tab", background=[("selected", T["bg"])], foreground=[("selected", T["accent"])])
        st.configure("Treeview", background=T["panel"], fieldbackground=T["panel"], foreground=T["fg"],
                     rowheight=26, borderwidth=0, font=("Segoe UI", 11))
        st.configure("Treeview.Heading", background=T["btn"], foreground=T["fg"], relief="flat",
                     font=("Segoe UI", 10, "bold"))
        st.map("Treeview", background=[("selected", T["accent"])])
        st.configure("Vertical.TScrollbar", background=T["btn"], troughcolor=T["panel"],
                     bordercolor=T["panel"], arrowcolor=T["fg"])
        st.configure("TSeparator", background=T["border"])
        self.root.configure(bg=T["bg"])
        self.canvas.configure(highlightbackground=T["border"])
        self.bar.configure(highlightbackground=T["border"], bg=T["panel"])
        if self.settings_win is not None:
            try:
                self.settings_win.configure(bg=T["bg"])
                for w in self.themed:
                    w.retheme(T)
            except tk.TclError:
                pass
        self.draw()
        self.draw_bar()

    # ----- состояние настроек -----
    def eval_on(self):
        return bool(self.settings["eval"])

    def need_analyzer(self):
        s = self.settings
        return (s["eval"] or s["show_best"] or s["trainer"] >= 0
                or (s["fx_enabled"] and s["fx_mode"] == "brilliant"))

    def set_coach_comment(self, text):
        self.coach_comment = text
        if hasattr(self, "coach_label"):
            self.coach_label.config(text=text)

    def coach_text(self, label):
        name = self.settings["trainer"]
        if name == 0:
            return {"brilliant": "Неплохо, даже я бы так сыграл.", "best": "Скучновато, но надёжно.",
                    "excellent": "Давление на позицию — вот что важно.", "inaccuracy": "Можно было выжать из позиции больше.",
                    "mistake": "Серьёзно? Ты просто отдал пешку.", "blunder": "Это уже слишком щедро. Верни материал и держи центр."}.get(label, "Развивай фигуры и не спеши.")
        if name == 1:
            return {"brilliant": "Чат, вы это видели?! Вот это темп!", "best": "Окей, берём-берём-берём и выигрываем темп.",
                    "excellent": "Тактика, темп, расчёт — именно так.", "inaccuracy": "Тут был более быстрый вариант.",
                    "mistake": "Не-не-не, сначала посчитай takes, takes, takes...", "blunder": "Буквально бесплатная фигура, просто забирай!"}.get(label, "Смотри на угрозы и считай варианты.")
        return {"brilliant": "Прекрасное решение. Вы заметили важную тактическую идею.", "best": "Хороший выбор: он соответствует принципам позиции.",
                "excellent": "Продолжайте развивать фигуры и улучшать их активность.", "inaccuracy": "Небольшая неточность. Проверьте все ответы соперника.",
                "mistake": "Остановитесь и оцените безопасность короля.", "blunder": "Зевок. Перед ходом всегда проверяйте шахи, взятия и угрозы."}.get(label, "Помните о развитии фигур, центре и рокировке.")

    def show_hint(self):
        if self.best_uci:
            self.set_coach_comment(f"Лучший ход: {self.best_uci[:2]}–{self.best_uci[2:4]}. Проверьте идею стрелки на доске.")
        else:
            self.set_coach_comment("Анализ ещё идёт — пока развивайте фигуры и защищайте короля.")

    def fx_side_ok(self, color):
        sides = self.settings["fx_sides"]
        return sides == "both" or (sides == "white") == (color == chess.WHITE)

    def apply_layout(self):
        if self.eval_on():
            self.bar.grid()
        else:
            self.bar.grid_remove()
            self.badge, self.badge_text = None, ""
        self.refresh_info()

    def refresh_info(self):
        parts = []
        if self.eval_on() and self.badge_text:
            parts.append(self.badge_text)
        if not self.settings["self_play"]:
            parts.append(f"Бот: {LEVELS[self.settings['level']]['name']}")
        self.eval_label.config(text="  ·  ".join(parts) if parts else " ")

    # ----- партия -----
    def new_game(self):
        self.storm.clear()
        self.video.stop()
        self.epoch += 1
        self.board = chess.Board()
        self.selected = self.last = None
        self.busy = self.animating = False
        self.anim = None
        self.badge, self.badge_text = None, ""
        self.best_uci = None
        self.labels = {}
        self.bar_cp = self.bar_disp = 0.0
        self.update_status()
        self.refresh_moves()
        self.refresh_info()
        self.draw()
        self.draw_bar()
        self.request_pos()

    def undo(self):
        if self.animating or not self.board.move_stack:
            return
        n = 1 if (self.settings["self_play"] or self.board.turn == chess.BLACK) else 2
        for _ in range(min(n, len(self.board.move_stack))):
            self.board.pop()
        self.epoch += 1                          # отменяет ответ бота и устаревший анализ
        self.storm.clear()
        self.video.stop()
        self.busy = False
        self.selected = None
        self.badge, self.badge_text = None, ""
        self.best_uci = None
        stack = self.board.move_stack
        self.last = (stack[-1].from_square, stack[-1].to_square) if stack else None
        self.labels = {p: l for p, l in self.labels.items() if p <= len(stack)}
        self.update_status()
        self.refresh_moves()
        self.refresh_info()
        self.draw()
        self.request_pos()

    def copy_pgn(self):
        game = chess.pgn.Game.from_board(self.board)
        game.headers["Event"] = APP_NAME
        game.headers["White"] = "Игрок"
        game.headers["Black"] = ("Игрок" if self.settings["self_play"]
                                 else f"Бот ({LEVELS[self.settings['level']]['name']})")
        self.root.clipboard_clear()
        self.root.clipboard_append(str(game))
        self.eval_label.config(text="PGN скопирован в буфер обмена ✓")
        self.root.after(2000, self.refresh_info)

    def draw_reason(self):
        b = self.board
        if b.is_stalemate():
            return "Пат — ничья"
        if b.is_insufficient_material():
            return "Ничья — недостаточно материала"
        if b.is_repetition(3):
            return "Ничья — троекратное повторение"
        if b.can_claim_fifty_moves() or b.is_seventyfive_moves():
            return "Ничья — правило 50 ходов"
        return "Ничья"

    def update_status(self):
        b = self.board
        if b.is_checkmate():
            return
        if b.is_game_over(claim_draw=True):
            self.status.config(text=self.draw_reason())
        elif self.busy:
            self.status.config(text="Бот думает… (чёрные)")
        elif self.settings["self_play"]:
            self.status.config(text="Ход белых" if b.turn == chess.WHITE else "Ход чёрных")
        else:
            self.status.config(text="Ваш ход (белые)")

    def refresh_moves(self):
        tv = self.moves
        tv.delete(*tv.get_children())
        b = chess.Board()
        rows = []
        for i, m in enumerate(self.board.move_stack):
            san = b.san(m)
            b.push(m)
            if self.eval_on():
                san += SUFFIX.get(self.labels.get(i + 1), "")
            if i % 2 == 0:
                rows.append([i // 2 + 1, san, ""])
            else:
                rows[-1][2] = san
        ids = [tv.insert("", "end", values=r) for r in rows]
        if ids:
            tv.see(ids[-1])

    # ----- отрисовка -----
    def sq_xy(self, sq):
        return chess.square_file(sq) * CELL, (7 - chess.square_rank(sq)) * CELL

    def draw_piece(self, c, cx, cy, sym):
        glyph = SOLID[sym.lower()]
        font = ("Segoe UI Symbol", int(CELL * 0.7))
        if sym.isupper():
            for dx, dy in ((-1.5, 0), (1.5, 0), (0, -1.5), (0, 1.5), (-1.2, -1.2), (1.2, 1.2),
                           (-1.2, 1.2), (1.2, -1.2)):
                c.create_text(cx + dx, cy + dy, text=glyph, font=font, fill="#1b1b1b")
            c.create_text(cx, cy, text=glyph, font=font, fill="#fbfbfb")
        else:
            c.create_text(cx, cy, text=glyph, font=font, fill="#161616")

    def draw(self):
        # Кадр доски не меняется при каждом poll_results: пропускаем холостой redraw.
        key = (self.board.fen(), self.selected, self.last, self.best_uci, self.badge,
               self.settings["show_best"],
               ((self.anim["to"], round((time.time() - self.anim["t0"]) / 0.015))
                if self.anim else None), self.settings["board_theme"])
        if key == self._last_draw_key:
            return
        self._last_draw_key = key
        c = self.canvas
        c.delete("all")
        _, light, dark = BOARD_THEMES[self.settings["board_theme"]]
        check_sq = self.board.king(self.board.turn) if self.board.is_check() else None
        targets = set()
        if self.selected is not None:
            targets = {m.to_square for m in self.board.legal_moves if m.from_square == self.selected}
        hide = self.anim["to"] if self.anim else None
        for rank in range(8):
            for file in range(8):
                sq = chess.square(file, 7 - rank)
                x, y = file * CELL, rank * CELL
                is_light = (file + rank) % 2 == 0
                color = light if is_light else dark
                if self.last and sq in self.last:
                    color = HL_MOVE
                if sq == self.selected:
                    color = HL_SEL
                if sq == check_sq:
                    color = HL_CHECK
                c.create_rectangle(x, y, x + CELL, y + CELL, fill=color, outline="")
                tcol = dark if is_light else light
                if file == 0:
                    c.create_text(x + 4, y + 8, text=str(8 - rank), anchor="w",
                                  font=("Segoe UI", 8, "bold"), fill=tcol)
                if rank == 7:
                    c.create_text(x + CELL - 4, y + CELL - 8, text="abcdefgh"[file], anchor="e",
                                  font=("Segoe UI", 8, "bold"), fill=tcol)
        for sq, piece in self.board.piece_map().items():
            if sq == hide:
                continue
            x, y = self.sq_xy(sq)
            self.draw_piece(c, x + CELL / 2, y + CELL / 2 + 1, piece.symbol())
        for sq in targets:
            x, y = self.sq_xy(sq)
            if self.board.piece_at(sq) or self.board.is_en_passant(chess.Move(self.selected, sq)):
                c.create_oval(x + 3, y + 3, x + CELL - 3, y + CELL - 3, outline="#6b8e23", width=4)
            else:
                c.create_oval(x + CELL * 0.38, y + CELL * 0.38, x + CELL * 0.62, y + CELL * 0.62,
                              fill="#6b8e23", outline="")
        if self.anim:
            a = self.anim
            t = min(1.0, (time.time() - a["t0"]) / a["dur"])
            t = t * t * (3 - 2 * t)                       # smoothstep
            fx, fy = self.sq_xy(a["from"])
            tx, ty = self.sq_xy(a["to"])
            self.draw_piece(c, fx + (tx - fx) * t + CELL / 2, fy + (ty - fy) * t + CELL / 2 + 1, a["sym"])
        if self.badge and self.eval_on() and not self.anim:
            sq, label = self.badge
            sym, col, _ = BADGES[label]
            x, y = self.sq_xy(sq)
            x, y = x + CELL - 13, y + 13
            c.create_oval(x - 11, y - 11, x + 11, y + 11, fill=col, outline="white", width=1)
            c.create_text(x, y, text=sym, fill="white", font=("Segoe UI", 9, "bold"))
        if self.arrow_visible():
            m = chess.Move.from_uci(self.best_uci)
            x1, y1 = self.sq_xy(m.from_square)
            x2, y2 = self.sq_xy(m.to_square)
            c.create_line(x1 + CELL / 2, y1 + CELL / 2, x2 + CELL / 2, y2 + CELL / 2,
                          width=CELL * 0.16, fill=ARROW_COLOR, capstyle="round",
                          arrow="last", arrowshape=(CELL * 0.30, CELL * 0.36, CELL * 0.15))

    def arrow_visible(self):
        return (bool(self.settings.get("show_best", False)) and self.best_uci and not self.busy and not self.anim
                and not self.board.is_game_over(claim_draw=True) and self.human_turn())

    def draw_bar(self):
        b = self.bar
        b.delete("all")
        h = CELL * 8
        white = win_pct(self.bar_disp) / 100.0
        split = h * (1 - white)
        b.create_rectangle(0, 0, 28, split, fill="#403d39", outline="")
        b.create_rectangle(0, split, 28, h, fill="#ffffff", outline="")
        cp = self.bar_cp
        txt = "M" if abs(cp) >= 9000 else f"{abs(cp) / 100:.1f}"
        if cp >= 0:
            b.create_text(14, h - 10, text=txt, fill="#333", font=("Segoe UI", 8, "bold"))
        else:
            b.create_text(14, 10, text=txt, fill="#eee", font=("Segoe UI", 8, "bold"))

    def set_bar(self, cp):
        self.bar_cp = cp
        if self._bar_job is None:
            self._bar_tick()

    def _bar_tick(self):
        d = self.bar_cp - self.bar_disp
        self.bar_disp += d * 0.2
        done = abs(d) < 3
        if done:
            self.bar_disp = self.bar_cp
        self.draw_bar()
        self._bar_job = None if done else self.root.after(16, self._bar_tick)

    # ----- ход игрока -----
    def human_turn(self):
        return self.settings["self_play"] or self.board.turn == chess.WHITE

    def on_click(self, e):
        if (self.busy or self.animating or not self.human_turn()
                or self.board.is_game_over(claim_draw=True)):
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
            if sel_piece and sel_piece.piece_type == chess.PAWN and chess.square_rank(sq) in (0, 7):
                move.promotion = chess.QUEEN
            if move in self.board.legal_moves:
                self.make_move(move)
                return
            self.selected = sq if mine else None
        self.draw()

    def make_move(self, move):
        mover = self.board.turn
        piece = self.board.piece_at(move.from_square)
        fen_before = self.board.fen()
        self.board.push(move)
        ply = len(self.board.move_stack)
        self.last = (move.from_square, move.to_square)
        self.selected = None
        self.badge, self.badge_text = None, ""
        self.best_uci = None
        self.labels.pop(ply, None)
        if self.need_analyzer() and self.ensure_analyzer():
            self.analyzer.submit({"kind": "move", "fen": fen_before, "uci": move.uci(),
                                  "ply": ply, "epoch": self.epoch})
        self.refresh_moves()
        self.refresh_info()
        epoch = self.epoch
        if self.settings["slide_anim"]:
            self.animating = True
            self.anim = {"from": move.from_square, "to": move.to_square,
                         "sym": piece.symbol(), "t0": time.time(), "dur": 0.2}
            self._anim_step(lambda: self.after_move(mover, epoch), epoch)
        else:
            self.after_move(mover, epoch)

    def _anim_step(self, done, epoch):
        if epoch != self.epoch:
            return
        if self.anim is None or time.time() - self.anim["t0"] >= self.anim["dur"]:
            self.anim = None
            self.animating = False
            done()
            return
        self.draw()
        self.root.after(15, lambda: self._anim_step(done, epoch))

    def after_move(self, mover, epoch):
        if epoch != self.epoch:
            return
        self.draw()
        mate = self.board.is_checkmate()
        s = self.settings
        if s["fx_enabled"] and s["fx_mode"] == "every" and not mate and self.fx_side_ok(mover):
            self.storm.fire(sound=s["fx_sound"], icons=s["fx_icons"])
        if self.check_end():
            return
        self.update_status()
        self.maybe_bot()

    def _video_finished(self):
        self._last_draw_key = None
        self.draw()
        self.update_status()

    def check_end(self):
        b = self.board
        if b.is_checkmate():
            winner = not b.turn
            if self.settings["self_play"]:
                text = "Мат! Победили " + ("белые" if winner == chess.WHITE else "чёрные")
            else:
                text = "Мат! Вы победили" if winner == chess.WHITE else "Мат! Победил бот"
            self.status.config(text=text)
            self.storm.clear()
            if self.settings["mate_video"]:
                epoch = self.epoch
                self.root.after(900, lambda: epoch == self.epoch and self.video.play())
            self.draw()
            return True
        if b.is_game_over(claim_draw=True):
            self.status.config(text=self.draw_reason())
            self.draw()
            return True
        return False

    # ----- бот -----
    def maybe_bot(self):
        if (self.settings["self_play"] or self.board.turn != chess.BLACK
                or self.board.is_game_over(claim_draw=True)):
            self.busy = False
            self.update_status()
            return
        self.busy = True
        self.update_status()
        self.draw()
        epoch = self.epoch
        self.root.after(350, lambda: epoch == self.epoch and self.request_bot())

    def stockfish_path(self):
        p = self.settings.get("stockfish_path")
        if p and os.path.exists(p):
            return p
        p = find_stockfish()
        if p:
            self.settings["stockfish_path"] = p
            save_settings(self.settings)
        return p

    def request_bot(self):
        level = self.settings["level"]
        fen, epoch = self.board.fen(), self.epoch
        lv = LEVELS[level]
        if lv.get("kind") == "random":
            m = random_bot_move(self.board)
            self.results.put({"kind": "bot", "epoch": epoch, "fen": fen, "uci": m.uci()})
            return
        path = None if self.sf_bot_broken else self.stockfish_path()
        if path:
            if self.bot_worker is None or not self.bot_worker.is_alive():
                self.bot_worker = BotWorker(path, self.results)
                self.bot_worker.start()
            self.bot_worker.submit({"fen": fen, "level": level, "epoch": epoch})
            return
        # При отсутствии Stockfish тихо используем встроенный бот. Диалог здесь
        # раньше показывался во время каждого нового запуска/сбоя движка и
        # мешал игре.
        depth = 1 if level == 1 else (2 if level <= 3 else 3)

        def work():
            b = chess.Board(fen)
            m = random_bot_move(b) if (level == 1 and random.random() < 0.3) else builtin_bot_move(b, depth)
            self.results.put({"kind": "bot", "epoch": epoch, "fen": fen, "uci": m.uci()})
        threading.Thread(target=work, daemon=True).start()

    # ----- Stockfish (анализ) -----
    def ensure_analyzer(self):
        if self.analyzer is not None and self.analyzer.is_alive():
            return True
        path = self.stockfish_path()
        if not path:
            # Не открываем модальные окна автоматически: пользователь может
            # выбрать движок кнопкой «Указать stockfish.exe…» в настройках.
            self.set_coach_comment("Stockfish не найден — анализ отключён. Укажите stockfish.exe в настройках.")
            return False
        self.analyzer = Analyzer(path, self.results, lambda: self.epoch)
        self.analyzer.start()
        return True

    def request_pos(self):
        if not self.need_analyzer():
            return
        # Тренер не должен блокировать запуск диалогом, если Stockfish ещё не установлен.
        if (self.settings["trainer"] >= 0 and not self.settings["eval"]
                and not self.settings["show_best"] and not self.settings["fx_enabled"]
                and not self.stockfish_path()):
            self.set_coach_comment("Подключите Stockfish в настройках для точного разбора.")
            return
        if self.ensure_analyzer():
            self.analyzer.submit({"kind": "pos", "fen": self.board.fen(), "epoch": self.epoch})

    def disable_analysis(self):
        s = self.settings
        s["eval"] = s["show_best"] = False
        if s["fx_mode"] == "brilliant":
            s["fx_mode"] = "every"
        save_settings(s)
        for k in ("eval", "show_best", "fx_mode"):
            if k in self.vars:
                self.vars[k].set(s[k])
        self.apply_layout()
        self.draw()

    def poll_results(self):
        try:
            while True:
                try:
                    r = self.results.get_nowait()
                except queue.Empty:
                    break
                try:
                    self.handle_result(r)
                except Exception:
                    traceback.print_exc()
        finally:
            self.root.after(50, self.poll_results)

    def handle_result(self, r):
        kind = r["kind"]
        if kind == "error":
            self.analyzer = None
            self.set_coach_comment("Stockfish недоступен — анализ отключён. Можно выбрать другой файл в настройках.")
            self.disable_analysis()
            return
        if kind == "bot_error":
            self.bot_worker = None
            self.sf_bot_broken = True
            if self.busy:
                self.request_bot()
            return
        if r.get("epoch") != self.epoch:
            return
        if kind == "bot":
            if r["fen"] != self.board.fen() or self.settings["self_play"] or self.animating:
                if self.animating:
                    self.root.after(50, lambda: self.results.put(r))
                return
            self.busy = False
            self.make_move(chess.Move.from_uci(r["uci"]))
        elif kind == "pos":
            if r["fen"] == self.board.fen():
                self.best_uci = r["best"]
                self.set_bar(r["cp"])
                self.draw()
        elif kind == "move":
            ply = r["ply"]
            if ply > len(self.board.move_stack):
                return
            self.labels[ply] = r["label"]
            if ply == len(self.board.move_stack):
                self.best_uci = r["best"]
                self.set_bar(r["cp"])
                self.badge = (r["sq"], r["label"])
                self.badge_text = f"{r['san']}: {BADGES[r['label']][2]}"
                self.set_coach_comment(self.coach_text(r["label"]))
                s = self.settings
                if (r["label"] == "brilliant" and s["fx_enabled"] and s["fx_mode"] == "brilliant"
                        and self.fx_side_ok(r["color"])):
                    self.storm.fire(sound=s["fx_sound"], icons=s["fx_icons"])
                self.refresh_info()
            self.refresh_moves()
            self.draw()

    # ----- настройки -----
    def open_settings(self):
        if self.settings_win is not None:
            try:
                self.settings_win.lift()
                return
            except tk.TclError:
                self.settings_win = None
        T = self.T
        win = tk.Toplevel(self.root)
        self.settings_win = win
        win.title(f"{APP_NAME} — Настройки")
        win.resizable(False, False)
        win.transient(self.root)
        win.configure(bg=T["bg"])
        win.protocol("WM_DELETE_WINDOW", self._close_settings)
        self.vars, self.fx_widgets, self.themed = {}, [], []
        self.settings_controls = {}

        nb = ttk.Notebook(win)
        nb.pack(fill="both", expand=True, padx=12, pady=(12, 6))

        def tab(title):
            f = ttk.Frame(nb, padding=18)
            nb.add(f, text=title)
            return f

        def check(parent, key, text):
            v = tk.BooleanVar(value=self.settings[key])
            cb = ttk.Checkbutton(parent, text=text, variable=v, command=lambda: self.on_setting(key))
            cb.pack(anchor="w", pady=4)
            self.vars[key] = v
            return cb

        def radios(parent, key, options):
            v = tk.StringVar(value=self.settings[key])
            self.vars[key] = v
            row = ttk.Frame(parent)
            row.pack(anchor="w", pady=(0, 6))
            ws = []
            for val, text in options:
                rb = ttk.Radiobutton(row, text=text, value=val, variable=v,
                                     command=lambda: self.on_setting(key))
                rb.pack(side="left", padx=(0, 12))
                ws.append(rb)
            return ws

        # --- Игра ---
        g = tab("Игра")
        ttk.Label(g, text="Сложность бота", style="H.TLabel").pack(anchor="w", pady=(0, 4))
        slider = DifficultySlider(g, self.settings["level"], self.set_level, T)
        slider.pack(pady=(0, 8))
        self.themed.append(slider)
        self.settings_controls["level"] = slider
        ttk.Label(g, text="Тренер", style="H.TLabel").pack(anchor="w", pady=(8, 4))
        trainer_slider = TrainerSlider(g, self.settings["trainer"], self.set_trainer, T)
        trainer_slider.pack(pady=(0, 8))
        self.themed.append(trainer_slider)
        self.settings_controls["trainer"] = trainer_slider
        check(g, "self_play", "Игра с самим собой (ходы за обе стороны)")
        check(g, "slide_anim", "Плавное скольжение фигур")
        ttk.Separator(g).pack(fill="x", pady=10)
        self.sf_var = tk.StringVar()
        self._update_sf_label()
        ttk.Label(g, text="Stockfish:", style="H.TLabel").pack(anchor="w")
        ttk.Label(g, textvariable=self.sf_var, style="Sub.TLabel", wraplength=380).pack(anchor="w", pady=2)
        ttk.Button(g, text="Указать stockfish.exe…", command=self.pick_stockfish).pack(anchor="w", pady=4)

        # --- Вид ---
        v = tab("Вид")
        check(v, "dark", "Тёмная тема")
        ttk.Label(v, text="Цвет доски", style="H.TLabel").pack(anchor="w", pady=(12, 6))
        sw = Swatches(v, self.settings["board_theme"], self.set_board_theme, T)
        sw.pack(anchor="w")
        self.themed.append(sw)
        self.settings_controls["board_theme"] = sw

        # --- Анализ ---
        a = tab("Анализ")
        check(a, "eval", "Оценка ходов (полоска и значки ходов)")
        check(a, "show_best", "Показывать лучшие ходы (стрелка Stockfish)")
        ttk.Label(a, text="Работает через Stockfish. Стрелка показывает лучший ход для стороны, "
                          "которая сейчас ходит.", style="Sub.TLabel", wraplength=380).pack(anchor="w", pady=8)

        # --- Эффекты ---
        e = tab("Эффекты")
        check(e, "fx_enabled", "Крики и значки !! (Brilliant)")
        sub = ttk.Frame(e)
        sub.pack(fill="x", padx=(24, 0), pady=(2, 6))
        self.fx_widgets.append(check(sub, "fx_sound", "Звук (крик)"))
        self.fx_widgets.append(check(sub, "fx_icons", "Значки !! на весь экран"))
        l1 = ttk.Label(sub, text="Для чьих ходов:", style="H.TLabel")
        l1.pack(anchor="w", pady=(8, 2))
        self.fx_widgets.append(l1)
        self.fx_widgets += radios(sub, "fx_sides", [("white", "Белые"), ("black", "Чёрные"), ("both", "Обе стороны")])
        l2 = ttk.Label(sub, text="Когда срабатывает:", style="H.TLabel")
        l2.pack(anchor="w", pady=(4, 2))
        self.fx_widgets.append(l2)
        self.fx_widgets += radios(sub, "fx_mode", [("every", "После каждого хода"),
                                                   ("brilliant", "Только на блестящих (анализ)")])
        bt = ttk.Button(sub, text="▶ Проверить эффект", command=self.test_fx)
        bt.pack(anchor="w", pady=6)
        self.fx_widgets.append(bt)
        ttk.Separator(e).pack(fill="x", pady=8)
        check(e, "mate_video", "Видео на весь экран при мате")
        self._refresh_fx_state()

        actions = ttk.Frame(win)
        actions.pack(fill="x", padx=12, pady=(4, 12))
        ttk.Button(actions, text="Вернуть настройки по умолчанию",
                   command=self.reset_settings).pack(side="left")
        ttk.Button(actions, text="Закрыть", command=self._close_settings).pack(side="right")

    def _refresh_fx_state(self):
        flag = "!disabled" if self.settings["fx_enabled"] else "disabled"
        for w in self.fx_widgets:
            try:
                w.state([flag])
            except tk.TclError:
                pass

    def _update_sf_label(self):
        p = self.settings.get("stockfish_path") or find_stockfish()
        self.sf_var.set(p if p else "не найден (бот ≥ «Лёгкий» и анализ будут недоступны)")

    def pick_stockfish(self):
        path = filedialog.askopenfilename(title="Укажите stockfish.exe",
                                          filetypes=[("Stockfish", "*.exe"), ("Все файлы", "*.*")])
        if not path:
            return
        self.settings["stockfish_path"] = path
        save_settings(self.settings)
        for w in (self.analyzer, self.bot_worker):
            if w is not None:
                w.stop()
        self.analyzer = self.bot_worker = None
        self.sf_bot_broken = False
        self._update_sf_label()
        self.request_pos()

    def _close_settings(self):
        if self.settings_win is not None:
            try:
                self.settings_win.destroy()
            except tk.TclError:
                pass
        self.settings_win = None
        self.themed = []

    def set_level(self, v):
        self.settings["level"] = v
        save_settings(self.settings)
        self.refresh_info()

    def set_trainer(self, v):
        self.settings["trainer"] = v
        self.coach_name.set(TRAINERS[v]["name"])
        save_settings(self.settings)
        self.set_coach_comment("Сделайте ход — разберём его вместе.")
        if self.need_analyzer():
            self.request_pos()

    def set_board_theme(self, key):
        self.settings["board_theme"] = key
        save_settings(self.settings)
        self.draw()

    def test_fx(self):
        s = self.settings
        self.storm.fire(sound=s["fx_sound"], icons=s["fx_icons"])

    def reset_settings(self):
        """Восстанавливает все настройки и сразу синхронизирует интерфейс."""
        self.settings = dict(DEFAULT_SETTINGS)
        save_settings(self.settings)
        self.sf_bot_broken = False

        # После сброса анализ выключен, поэтому останавливаем старые потоки.
        for worker in (self.analyzer, self.bot_worker):
            if worker is not None:
                worker.stop()
        self.analyzer = self.bot_worker = None
        self.storm.clear()
        stop_sound()

        for key, var in self.vars.items():
            if key in self.settings:
                var.set(self.settings[key])
        slider = self.settings_controls.get("level")
        if slider is not None:
            slider.value = self.settings["level"]
            slider.pos = float(slider.value)
            slider._render()
        trainer_slider = self.settings_controls.get("trainer")
        if trainer_slider is not None:
            trainer_slider.value = self.settings["trainer"]
            trainer_slider.pos = float(trainer_slider.value)
            trainer_slider._render()
        swatches = self.settings_controls.get("board_theme")
        if swatches is not None:
            swatches.current = self.settings["board_theme"]
            swatches._render()

        self.coach_name.set(TRAINERS[self.settings["trainer"]]["name"])
        self.set_coach_comment("Сделайте ход — разберём его вместе.")
        self._last_draw_key = None
        self._update_sf_label()
        self._refresh_fx_state()
        self.apply_theme()
        self.apply_layout()
        self.refresh_moves()
        self.update_status()
        self.draw()

    def on_setting(self, key):
        s = self.settings
        s[key] = self.vars[key].get()
        if key == "dark":
            self.apply_theme()
        elif key in ("eval", "show_best", "fx_mode", "fx_enabled"):
            if key == "fx_enabled":
                self._refresh_fx_state()
                if not s["fx_enabled"]:
                    self.storm.clear()
                    stop_sound()
            if self.need_analyzer():
                if self.ensure_analyzer():
                    self.request_pos()
            if not s["eval"]:
                self.badge, self.badge_text = None, ""
            self.apply_layout()
            self.refresh_moves()
        elif key == "self_play":
            if (not s["self_play"] and not self.busy and not self.animating
                    and self.board.turn == chess.BLACK and not self.board.is_game_over(claim_draw=True)):
                self.maybe_bot()
            else:
                self.update_status()
            self.refresh_info()
        save_settings(s)
        self.draw()

    def on_close(self):
        self.video.close()
        self.storm.clear()
        stop_sound()
        for w in (self.analyzer, self.bot_worker):
            if w is not None:
                w.stop()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    ChessApp(root)
    root.mainloop()
