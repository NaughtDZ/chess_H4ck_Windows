"""
Mouse automation and underlying window click-through controller.
Uses native Windows Win32 User32 APIs (SetCursorPos & mouse_event) for
ultra-lightweight, zero-dependency, fast mouse control and click-through automation.
"""
import ctypes
import time
import threading
from typing import Tuple, Optional

# Win32 API constants
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_MOVE = 0x0001


def win32_click(x: int, y: int) -> None:
    """Perform a pure Win32 native mouse click without any external dependencies."""
    if hasattr(ctypes, 'windll') and hasattr(ctypes.windll, 'user32'):
        user32 = ctypes.windll.user32
        user32.SetCursorPos(int(x), int(y))
        time.sleep(0.01)
        user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.02)
        user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


class MouseController:
    def __init__(self, get_window_geometry_fn):
        """
        :param get_window_geometry_fn: Callable returning (win_x, win_y, win_w, win_h, status_h, board_h, flipped)
        """
        self.get_window_geometry_fn = get_window_geometry_fn
        self._user32 = ctypes.windll.user32 if hasattr(ctypes, 'windll') and hasattr(ctypes.windll, 'user32') else None
        self._is_executing = False

    def square_to_screen_coords(self, square_str: str) -> Optional[Tuple[int, int]]:
        """
        Convert algebraic square (e.g. 'e2') to absolute screen pixel coordinates (x, y).
        """
        if len(square_str) < 2:
            return None

        file_char = square_str[0].lower()
        rank_char = square_str[1]
        
        file_idx = ord(file_char) - ord('a')
        rank_idx = int(rank_char) - 1

        if not (0 <= file_idx <= 7 and 0 <= rank_idx <= 7):
            return None

        win_x, win_y, win_w, win_h, status_h, board_h, flipped = self.get_window_geometry_fn()
        square_size = win_w / 8.0

        if not flipped:
            # Standard orientation: White (rank 1/0) at bottom, Black (rank 8/7) at top
            center_x = win_x + (file_idx + 0.5) * square_size
            center_y = win_y + status_h + (7 - rank_idx + 0.5) * square_size
        else:
            # Flipped orientation: Black at bottom, White at top
            center_x = win_x + (7 - file_idx + 0.5) * square_size
            center_y = win_y + status_h + (rank_idx + 0.5) * square_size

        return int(center_x), int(center_y)

    def execute_move(self, hwnd: int, from_sq: str, to_sq: str, on_complete_callback=None) -> None:
        """
        Execute move on the underlying window in a background thread to prevent UI freezing.
        Temporarily enables click-through transparency on hwnd to click the browser below.
        """
        if self._is_executing:
            return

        from_coords = self.square_to_screen_coords(from_sq)
        to_coords = self.square_to_screen_coords(to_sq)

        if not from_coords or not to_coords:
            print(f"[MouseController] Invalid square coordinates: {from_sq} -> {to_sq}")
            return

        # Claim the guard before spawning the thread: two rapid presses of the
        # AI-move shortcut must not spawn two overlapping click sequences.
        self._is_executing = True

        def _worker():
            orig_style = None
            style_modified = False
            try:
                # Set window style to click-through
                if self._user32 and hwnd:
                    try:
                        orig_style = self._user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                        self._user32.SetWindowLongW(hwnd, GWL_EXSTYLE, orig_style | WS_EX_LAYERED | WS_EX_TRANSPARENT)
                        style_modified = True
                        time.sleep(0.02)
                    except Exception as e:
                        print(f"[MouseController] Transparency error: {e}")

                # Simulate native click on source square
                win32_click(from_coords[0], from_coords[1])
                time.sleep(0.06)
                
                # Simulate native click on destination square
                win32_click(to_coords[0], to_coords[1])
                time.sleep(0.04)

                if on_complete_callback:
                    on_complete_callback(from_sq, to_sq)

            except Exception as e:
                print(f"[MouseController] Automation error: {e}")
            finally:
                # Restore the original window style even if a click failed.
                if self._user32 and hwnd and style_modified and orig_style is not None:
                    try:
                        self._user32.SetWindowLongW(hwnd, GWL_EXSTYLE, orig_style)
                    except Exception as e:
                        print(f"[MouseController] Restore style error: {e}")
                self._is_executing = False

        thread = threading.Thread(target=_worker, daemon=True)
        try:
            thread.start()
        except Exception:
            self._is_executing = False
            raise
