"""
Global configuration and constants for the Chess Assistant overlay.
"""
import os
import sys

def get_resource_path(relative_path: str) -> str:
    """Get absolute path to resource, works for dev and for PyInstaller bundled exe."""
    # 1. PyInstaller bundled temp directory
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        bundle_path = os.path.join(sys._MEIPASS, relative_path)
        if os.path.exists(bundle_path):
            return bundle_path
    # 2. Next to the compiled .exe
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        exe_path = os.path.join(exe_dir, relative_path)
        if os.path.exists(exe_path):
            return exe_path
    # 3. Source directory
    base_dir = os.path.dirname(os.path.abspath(__file__))
    src_path = os.path.join(base_dir, relative_path)
    if os.path.exists(src_path):
        return src_path
    return os.path.join(base_dir, relative_path)


# Resources
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STOCKFISH_PATH = get_resource_path("stockfish-windows-x86-64-avx2.exe")
LOGO_PNG_PATH = get_resource_path("logo.png")
LOGO_ICO_PATH = get_resource_path("logo.ico")

# Window Dimensions & Positions
DEFAULT_WINDOW_WIDTH = 560
STATUS_BAR_HEIGHT = 166
DEFAULT_BOARD_HEIGHT = 560
DEFAULT_WINDOW_HEIGHT = STATUS_BAR_HEIGHT + DEFAULT_BOARD_HEIGHT

# Alpha transparency (0.0 fully transparent -> 1.0 fully opaque)
DEFAULT_WINDOW_ALPHA = 0.88
MIN_WINDOW_ALPHA = 0.25
MAX_WINDOW_ALPHA = 1.0
MIN_BOARD_SIZE = 240
MAX_BOARD_SIZE = 1200
# Minimum interval between board redraws while the window is being resized.
RESIZE_REDRAW_MS = 16

# Colors
COLOR_STATUS_BG = "#18181b"          # Slate dark for top status bar
COLOR_STATUS_TEXT = "#f4f4f5"        # Main text
COLOR_STATUS_ACCENT = "#38bdf8"      # Light blue accent
COLOR_STATUS_MUTED = "#94a3b8"       # Subtle gray text
COLOR_STATUS_SUCCESS = "#4ade80"     # Green for AI ready/best move
COLOR_STATUS_WARNING = "#facc15"     # Yellow for warnings/sandbox

COLOR_BOARD_BG = "#06080c"           # Canvas background (dark, hollow overlay look)
COLOR_BOARD_LINE = "#000000"         # Board grid lines (pure solid black, as in the original)
COLOR_SQUARE_LIGHT = "#222630"       # Light square (low-key dark charcoal)
COLOR_SQUARE_DARK = "#12151c"        # Dark square (low-key dark charcoal)
COLOR_HIGHLIGHT_FROM = "#22c55e"     # AI move source highlight
COLOR_HIGHLIGHT_TO = "#3b82f6"       # AI move target highlight
COLOR_ARROW = "#ef4444"              # Best move arrow color
COLOR_SELECTED = "#f59e0b"           # Selected piece highlight

# Piece Unicode Characters
UNICODE_PIECES = {
    # White pieces
    'P': '♙',
    'N': '♘',
    'B': '♗',
    'R': '♖',
    'Q': '♕',
    'K': '♔',
    # Black pieces
    'p': '♟',
    'n': '♞',
    'b': '♝',
    'r': '♜',
    'q': '♛',
    'k': '♚',
}

# Piece Colors
COLOR_WHITE_PIECE = "#ffffff"
COLOR_BLACK_PIECE = "#000000"
# Neon outlines: white pieces get neon pink, black pieces get neon blue.
COLOR_WHITE_PIECE_OUTLINE = "#ff3dda"
COLOR_BLACK_PIECE_OUTLINE = "#00e5ff"
COLOR_PIECE_OUTLINE = "#000000"      # Kept for backwards compatibility

# Overlay colors (attack-risk layer / move-gain layer)
COLOR_RISK_LOW = "#facc15"           # Low risk (yellow)
COLOR_RISK_HIGH = "#ef4444"          # High risk (red)
COLOR_GAIN_TIERS = (
    "#22c55e",                        # Best / near-best (green)
    "#84cc16",                        # Slight loss (lime)
    "#eab308",                        # Moderate loss (yellow)
    "#f97316",                        # Bad (orange)
    "#ef4444",                        # Blunder (red)
)
COLOR_GAIN_PENDING = "#0ea5e9"       # Candidate squares while engine is thinking
COLOR_OVERLAY_TEXT = "#ffffff"
COLOR_OVERLAY_TEXT_OUTLINE = "#111827"

# Hover tactical preview overlay (fork)
COLOR_CROSSHAIR = "#4ade80"              # Green hover crosshair
COLOR_TACTICAL_SHADOW = "#0b1220"        # Dark halo behind overlay lines
COLOR_TACTICAL_ATTACKER = "#ef4444"      # Ctrl: pieces able to attack the hovered square
COLOR_TACTICAL_ATTACK = "#38bdf8"        # Move: attacked enemy pieces
COLOR_TACTICAL_DEFEND = "#4ade80"        # Move: own pieces it defends
COLOR_TACTICAL_DEFENDED_BY = "#60a5fa"   # Move: own pieces defending the destination
COLOR_TACTICAL_PIN = "#c084fc"           # Move: pinned enemy pieces
COLOR_TACTICAL_DISCOVERED = "#f59e0b"    # Move: discovered attacks
COLOR_TACTICAL_LEGEND_BG = "#0b1220"
COLOR_TACTICAL_LEGEND_OUTLINE = "#334155"
COLOR_PV_WHITE = "#5eead4"             # White moves in the Shift PV preview
COLOR_PV_BLACK = "#f0abfc"             # Black moves in the Shift PV preview

# Engine Analysis Settings
# These are the built-in defaults.  Users can adjust them at runtime from the
# gear button (stored in .engine.ini next to the program); the settings panel
# shows these numbers as its defaults and offers a one-click reset.
ENGINE_DEFAULT_DEPTH = 15
ENGINE_TIME_LIMIT_MS = 500
ENGINE_THREADS = 2
ENGINE_HASH_MB = 64
# Per-candidate depth while scoring the legal destinations of the selected piece.
# Twelve plies is plenty to rank the moves of one piece while staying responsive.
ENGINE_MOVE_EVAL_DEPTH = 12
# Hard safety cap for the per-destination MultiPV search.
ENGINE_MOVE_EVAL_TIME_LIMIT_MS = 1000
# "Unlimited" strength search profile.  Defaults are tuned for responsiveness;
# all of these budgets are configurable from the gear settings panel.
ENGINE_UNLIMITED_DEPTH = 30
ENGINE_UNLIMITED_TIME_LIMIT_MS = 1000
ENGINE_UNLIMITED_MOVE_EVAL_DEPTH = 16
ENGINE_UNLIMITED_MOVE_EVAL_TIME_LIMIT_MS = 1000
# Number of continuation plies drawn after the red recommendation when Shift
# is held (the first PV move is already shown by the red arrow).
PV_PREVIEW_PLIES = 6
# Full-game review pre-analysis.  This runs in a separate background
# Stockfish process so it never blocks interactive move scoring.
REVIEW_ANALYSIS_DEPTH = 14
REVIEW_ANALYSIS_TIME_LIMIT_MS = 300
REVIEW_ANALYSIS_THREADS = 2
REVIEW_ANALYSIS_HASH_MB = 64
# Number of plies shown in each of the three review suggestion lines.
REVIEW_SUGGESTION_PLIES = 8
# Manual deep analysis ("深度分析") uses a separate full-strength engine and
# updates progress by depth.  It stops early once a forced mate is proven.
DEEP_ANALYSIS_TIME_LIMIT_MS = 20000
DEEP_ANALYSIS_DEPTH = 60
DEEP_ANALYSIS_THREADS = 2
DEEP_ANALYSIS_HASH_MB = 64

# AI playing strength
DEFAULT_AI_ELO = 3500
AI_ELO_MIN = 1320
AI_ELO_MAX = 3500
DEFAULT_AI_UNLIMITED = False
# Fallback UCI_Elo bounds.  The engine worker re-reads the real bounds from
# Stockfish at startup (Stockfish 18 reports 1320..3190).
ENGINE_ELO_MIN = 1320
ENGINE_ELO_MAX = 3190
