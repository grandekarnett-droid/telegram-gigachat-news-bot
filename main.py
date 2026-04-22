"""
Точка входа для запуска из IDE: делегирует news_bot.py.
Секреты — в .env (шаблон: .env.example).
"""

import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    bot = Path(__file__).resolve().parent / "news_bot.py"
    sys.argv[0] = str(bot)
    runpy.run_path(str(bot), run_name="__main__")
