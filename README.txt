telegram-gigachat-news-bot
==========================

Новостной Telegram-канал: источники RSS и/или публичные страницы каналов (t.me/s/...),
тексты через GigaChat, публикация в ваш канал.

Запуск локально (Windows):  run.ps1
Запуск вручную:            python -m venv venv  →  pip install -r requirements.txt  →  скопировать .env.example в .env

Деплой на Timeweb Cloud / VPS: см. DEPLOY.txt и deploy/news-bot.service

Основные файлы:
  news_bot.py
  telegram_web_parser.py
  telegram_agent.py   (если ENABLE_TELEGRAM_AGENT в news_bot.py)
  main.py             — запуск news_bot из IDE
