"""End-to-end flow through the real dispatcher with a fake Telegram API."""
import datetime as dt
import os
import re

import pytest
import pytest_asyncio
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import CopyMessage, TelegramMethod
from aiogram.types import CallbackQuery, Chat, Message, MessageId, Update, User

from bot.config import Config
from bot.db import Database
from bot.handlers import client, team

DSN = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")

CUSTOMER, ADMIN, STRANGER, TEAM_CHAT = 111, 900, 555, -1001
BOT_ID = 42


class FakeCryptoPay:
    def __init__(self, fail=False):
        self.fail = fail
        self.invoices: dict[int, dict] = {}

    async def create_invoice(self, order_id, cents, description):
        from bot.cryptopay import CryptoPayError
        if self.fail:
            raise CryptoPayError("createInvoice: test failure")
        inv_id = 5000 + order_id
        self.invoices[inv_id] = {"invoice_id": inv_id, "status": "active", "payload": str(order_id),
                                 "amount": f"{cents / 100:.2f}", "bot_invoice_url": f"https://t.me/CryptoBot?start=IV{inv_id}"}
        return self.invoices[inv_id]

    async def get_invoices(self, ids):
        return [self.invoices[i] for i in ids if i in self.invoices]

    def pay(self, inv_id):
        self.invoices[inv_id].update(status="paid", paid_amount="87.75", paid_asset="USDT")


class FakeSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self._mid = 1000

    async def make_request(self, bot, method, timeout=None):
        self.calls.append(method)
        self._mid += 1
        ret = method.__returning__
        if ret is Message or getattr(ret, "__args__", None) and Message in ret.__args__:
            chat_id = getattr(method, "chat_id", None) or 0
            return Message(
                message_id=getattr(method, "message_id", None) or self._mid,
                date=dt.datetime.now(), chat=Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
                from_user=User(id=BOT_ID, is_bot=True, first_name="Bot"), text=getattr(method, "text", None),
            )
        if isinstance(method, CopyMessage):
            return MessageId(message_id=self._mid)
        return True

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""

    def texts(self, chat_id=None):
        return [c.text for c in self.calls if getattr(c, "text", None) and (chat_id is None or getattr(c, "chat_id", None) == chat_id)]

    def last_markup(self, chat_id=None):
        for c in reversed(self.calls):
            if getattr(c, "reply_markup", None) and (chat_id is None or getattr(c, "chat_id", None) == chat_id):
                return c.reply_markup
        return None


@pytest_asyncio.fixture
async def env():
    db = await Database.connect(DSN)
    await db.pool.execute("DROP SCHEMA IF EXISTS smm CASCADE")
    await db.migrate()
    session = FakeSession()
    bot = Bot("42:TEST", session=session, default=DefaultBotProperties(parse_mode="HTML"))
    cfg = Config("42:TEST", DSN, TEAM_CHAT, frozenset({ADMIN}), None, False)
    cp = FakeCryptoPay()
    dp = Dispatcher(storage=MemoryStorage(), cfg=cfg, db=db, cryptopay=cp)
    routers = (client.router, team.router, team.admin, team.support)
    dp.include_routers(*routers)
    yield dp, bot, session, db
    for r in routers:  # module-level routers: detach so the next test can attach them again
        r._parent_router = None
    await db.close()


_uid = 0


def _u(user_id):
    return User(id=user_id, is_bot=False, first_name=f"U{user_id}", username=f"u{user_id}")


async def send(dp, bot, user_id, text=None, chat_id=None, photo=False, reply_to=None):
    global _uid
    _uid += 1
    chat_id = chat_id or user_id
    kw = {}
    if photo:
        from aiogram.types import PhotoSize
        kw["photo"] = [PhotoSize(file_id="f", file_unique_id="u", width=1, height=1)]
    msg = Message(message_id=_uid, date=dt.datetime.now(),
                  chat=Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
                  from_user=_u(user_id), text=text, reply_to_message=reply_to, **kw)
    await dp.feed_update(bot, Update(update_id=_uid, message=msg))


async def press(dp, bot, user_id, data, chat_id=None):
    global _uid
    _uid += 1
    chat_id = chat_id or user_id
    msg = Message(message_id=_uid, date=dt.datetime.now(),
                  chat=Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
                  from_user=User(id=BOT_ID, is_bot=True, first_name="Bot"), text="x")
    cq = CallbackQuery(id=str(_uid), from_user=_u(user_id), chat_instance="c", data=data, message=msg)
    await dp.feed_update(bot, Update(update_id=_uid, callback_query=cq))


def buttons(markup):
    return {b.text: b.callback_data for row in markup.inline_keyboard for b in row}


def find(markup, pattern):
    for text, data in buttons(markup).items():
        if re.search(pattern, text):
            return data
    raise AssertionError(f"no button {pattern!r} in {list(buttons(markup))}")


async def test_full_crypto_flow(env):
    dp, bot, s, db = env
    await send(dp, bot, CUSTOMER, "/start")
    assert "Choose language" in s.texts()[-1]
    await press(dp, bot, CUSTOMER, "lang:uk")
    assert "Вітаємо" in s.texts()[-1]

    await press(dp, bot, CUSTOMER, "menu:new")
    await press(dp, bot, CUSTOMER, find(s.last_markup(), "Підписники$"))
    await press(dp, bot, CUSTOMER, find(s.last_markup(), r"^1,000 .*\$45\.00"))
    assert "$45.00" in s.texts()[-1]
    await press(dp, bot, CUSTOMER, "cart:add:0")
    await press(dp, bot, CUSTOMER, find(s.last_markup(), "^Коментарі"))
    await press(dp, bot, CUSTOMER, find(s.last_markup(), r"^10 .*\$42\.75"))
    assert "Разом: $87.75" in s.texts()[-1]

    await press(dp, bot, CUSTOMER, "cart:checkout:0")
    await send(dp, bot, CUSTOMER, "not a valid name!")
    assert "Не схоже" in s.texts()[-1]
    await send(dp, bot, CUSTOMER, "@My_Brand")
    assert "посилання на пост" in s.texts()[-1]
    await send(dp, bot, CUSTOMER, "https://evil.com/p/xyz12/")
    assert "Це не посилання" in s.texts()[-1]
    await send(dp, bot, CUSTOMER, "https://www.instagram.com/p/ABCDE12345/?igsh=1")
    assert "Побажання" in s.texts()[-1]
    await send(dp, bot, CUSTOMER, "англійською, про каву <b>")
    summary = s.texts()[-1]
    assert "@my_brand" in summary and "&lt;b&gt;" in summary and "$87.75" in summary

    await press(dp, bot, CUSTOMER, "flow:confirm")
    order_id = await db.pool.fetchval("SELECT max(id) FROM smm.orders")
    invoice_msg = s.texts(CUSTOMER)[-1]
    assert f"#{order_id}" in invoice_msg and "$87.75" in invoice_msg and "автоматично" in invoice_msg
    pay_btn = s.last_markup(CUSTOMER).inline_keyboard[0][0]
    assert pay_btn.url.startswith("https://t.me/CryptoBot")
    order = await db.order(order_id)
    assert order["payment_method"] == "crypto" and order["crypto_invoice_id"] == 5000 + order_id
    assert any(f"Заказ #{order_id}" in x for x in s.texts(TEAM_CHAT))
    assert not any("переказ" in x.lower() or "картк" in x.lower() for x in s.texts(CUSTOMER))

    # the watcher sees the payment and marks the order paid by itself
    import asyncio
    from bot.main import crypto_watcher
    cp = dp["cryptopay"]
    cp.pay(5000 + order_id)
    task = asyncio.create_task(crypto_watcher(bot, dp["cfg"], db, cp, every=0.05))
    for _ in range(40):
        await asyncio.sleep(0.05)
        if (await db.order(order_id))["status"] == "paid":
            break
    task.cancel()
    assert (await db.order(order_id))["status"] == "paid"
    assert "Оплату замовлення" in s.texts(CUSTOMER)[-1]

    # a stranger can't press team buttons
    await press(dp, bot, STRANGER, f"team:take:{order_id}", chat_id=TEAM_CHAT)
    assert (await db.order(order_id))["status"] == "paid"

    for action, status in [("take", "in_progress"), ("done", "done")]:
        await press(dp, bot, ADMIN, f"team:{action}:{order_id}", chat_id=TEAM_CHAT)
        assert (await db.order(order_id))["status"] == status
    assert "виконано" in s.texts(CUSTOMER)[-1]

    # pressing again is harmless
    await press(dp, bot, ADMIN, f"team:confirm_pay:{order_id}", chat_id=TEAM_CHAT)
    assert (await db.order(order_id))["status"] == "done"

    await send(dp, bot, CUSTOMER, "/orders")
    assert f"#{order_id}" in s.texts()[-1] and "виконано" in s.texts()[-1]


async def test_cannot_pay_someone_elses_order(env):
    dp, bot, s, db = env
    await send(dp, bot, CUSTOMER, "/start")
    await press(dp, bot, CUSTOMER, "lang:en")
    await press(dp, bot, CUSTOMER, "menu:new")
    await press(dp, bot, CUSTOMER, find(s.last_markup(), "^Followers$"))
    await press(dp, bot, CUSTOMER, find(s.last_markup(), r"^100 "))
    await press(dp, bot, CUSTOMER, "cart:checkout:0")
    await send(dp, bot, CUSTOMER, "brand")
    await press(dp, bot, CUSTOMER, "flow:confirm")
    oid = await db.pool.fetchval("SELECT max(id) FROM smm.orders")
    n = len(s.calls)
    await send(dp, bot, STRANGER, "/start")
    await press(dp, bot, STRANGER, f"pay:crypto:{oid}")
    assert not any("CryptoBot?start" in str(getattr(c, "reply_markup", "")) for c in s.calls[n:])


async def test_support_relay(env):
    dp, bot, s, db = env
    await send(dp, bot, CUSTOMER, "/start")
    await press(dp, bot, CUSTOMER, "lang:ru")
    await send(dp, bot, CUSTOMER, "Здравствуйте, вопрос по заказу")
    relayed = s.texts(TEAM_CHAT)[-1]
    assert f"#client{CUSTOMER}" in relayed
    orig = Message(message_id=5, date=dt.datetime.now(), chat=Chat(id=TEAM_CHAT, type="supergroup"),
                   from_user=User(id=BOT_ID, is_bot=True, first_name="Bot"), text=relayed)
    await send(dp, bot, ADMIN, "Добрый день! Всё в работе", chat_id=TEAM_CHAT, reply_to=orig)
    assert "Всё в работе" in s.texts(CUSTOMER)[-1]


async def test_admin_commands(env):
    dp, bot, s, db = env
    await send(dp, bot, STRANGER, "/settings")
    assert not any("Настройки" in x for x in s.texts(STRANGER))
    await send(dp, bot, ADMIN, "/settings")
    assert "крипта" in s.texts(ADMIN)[-1] and "подключена" in s.texts(ADMIN)[-1]
    await send(dp, bot, ADMIN, "/setcard 1234")
    assert await db.get_setting("card_details") != "1234"


async def test_invoice_failure_offers_retry(env):
    dp, bot, s, db = env
    dp["cryptopay"].fail = True
    await send(dp, bot, CUSTOMER, "/start")
    await press(dp, bot, CUSTOMER, "lang:ru")
    await send(dp, bot, CUSTOMER, "/new")
    await press(dp, bot, CUSTOMER, find(s.last_markup(), "^Подписчики$"))
    await press(dp, bot, CUSTOMER, find(s.last_markup(), r"^100 "))
    await press(dp, bot, CUSTOMER, "cart:checkout:0")
    await send(dp, bot, CUSTOMER, "brand")
    await press(dp, bot, CUSTOMER, "flow:confirm")
    oid = await db.pool.fetchval("SELECT max(id) FROM smm.orders")
    assert "Не получилось" in s.texts(CUSTOMER)[-1]
    retry = find(s.last_markup(CUSTOMER), "Попробовать")
    dp["cryptopay"].fail = False
    await press(dp, bot, CUSTOMER, retry)
    assert f"#{oid}" in s.texts(CUSTOMER)[-1]
    assert (await db.order(oid))["crypto_invoice_id"] == 5000 + oid

async def test_team_chat_migration(env):
    dp, bot, s, db = env
    cfg = dp["cfg"]
    new_id = -1009999
    global _uid
    _uid += 1
    msg = Message(message_id=_uid, date=dt.datetime.now(), chat=Chat(id=TEAM_CHAT, type="group"),
                  from_user=_u(ADMIN), migrate_to_chat_id=new_id)
    await dp.feed_update(bot, Update(update_id=_uid, message=msg))
    assert cfg.team_chat_id == new_id
    assert await db.get_setting("team_chat_migration") == f"{TEAM_CHAT}:{new_id}"
    # a fresh start with the old env value picks up the new chat
    from bot.notify import load_team_chat_migration
    cfg.team_chat_id = TEAM_CHAT
    await load_team_chat_migration(cfg, db)
    assert cfg.team_chat_id == new_id
    cfg.team_chat_id = TEAM_CHAT


async def test_start_in_group_gives_hint(env):
    dp, bot, s, db = env
    from aiogram.types import User as TgUser
    bot._me = TgUser(id=BOT_ID, is_bot=True, first_name="Bot", username="Boost_ss_bot")
    await send(dp, bot, ADMIN, "/start", chat_id=TEAM_CHAT)
    assert "@Boost_ss_bot" in s.texts(TEAM_CHAT)[-1]


async def test_new_command_opens_catalog(env):
    dp, bot, s, db = env
    await send(dp, bot, CUSTOMER, "/start")
    await press(dp, bot, CUSTOMER, "lang:ru")
    await send(dp, bot, CUSTOMER, "/new")
    assert "Какую услугу" in s.texts()[-1]
    assert "Подписчики" in buttons(s.last_markup())


async def test_menu_setup():
    from bot.main import MENU, setup_menu
    session = FakeSession()
    b = Bot("42:TEST", session=session)
    await setup_menu(b)
    names = [type(c).__name__ for c in session.calls]
    assert names.count("SetMyCommands") == 5 and "DeleteMyCommands" in names
    assert all(len(items) == 5 for items in MENU.values())
