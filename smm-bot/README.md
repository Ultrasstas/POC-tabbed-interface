# SMM-бот для Instagram

Telegram-бот: клиент выбирает услуги и пакеты, бот считает сумму, принимает оплату
(перевод на карту или крипта через @CryptoBot) и передаёт заказ в группу команды.

Подробности о продукте: [docs/DISCOVERY.md](docs/DISCOVERY.md).

## Как устроено

| Файл | Что делает |
|---|---|
| `bot/handlers/client.py` | Сценарий клиента: язык → услуги → корзина → ник → ссылки → оплата |
| `bot/handlers/team.py` | Кнопки статусов в группе команды, команды админа, поддержка |
| `bot/db.py` | Работа с базой: заказы, цены, атомарная смена статусов |
| `bot/texts.py` | Все тексты на RU / UA / EN |
| `bot/cryptopay.py` | Счета в Crypto Pay и проверка оплаты |
| `migrations/` | Таблицы и каталог с ценами (применяются автоматически при запуске) |

## Запуск на Railway

1. New Project → Deploy from GitHub repo → этот репозиторий.
2. Добавить базу: + New → Database → PostgreSQL.
3. Settings → **Root Directory**: `smm-bot`.
4. Variables: `DATABASE_URL=${{Postgres.DATABASE_URL}}` и остальные из `.env.example`.
5. Deploy. Таблицы и каталог создадутся сами при первом запуске.

## Команды

Для всех: `/start`, `/orders`, `/support`, `/language`, `/id`.

Для команды (в личке с ботом):
- `/setcard <реквизиты>`: номер карты, который видят клиенты.
- `/setrate <курс>`: курс гривны, чтобы показывать сумму в ₴ (`/setrate off` выключает).
- `/setsupport <@контакт>`: контакт поддержки. Если пусто, вопросы клиентов приходят в группу, отвечать на них через Reply.
- `/settings`, `/active`: текущие настройки и активные заказы.

## Как поменять цены

Railway → проект `smm-boost-bot` → сервис **Postgres** → вкладка **Data** → таблица `smm.packages`
→ колонка `price_cents` (в центах: `4500` = $45.00). Чтобы скрыть пакет, поставьте `is_active = false`
(для услуги целиком: таблица `smm.services`). Изменения действуют сразу, перезапуск не нужен.

## Как добавить сотрудника

1. Сотрудник пишет боту `/id` и присылает число.
2. Railway → сервис `bot` → Variables → `ADMIN_IDS`: числа через запятую, например `200247912,123456789`.

## Тесты

```bash
pip install -r requirements-dev.txt
TEST_DATABASE_URL=postgresql://user:pass@localhost/test pytest
```
