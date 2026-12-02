import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from telethon import errors, types

from app.files import BLOCK

DATE = datetime(2024, 4, 19, 12, tzinfo=UTC)
ACCOUNT = types.User(101, is_self=True, first_name="Анна", username="anna")
SENDER = types.User(202, first_name="Марина")
CHANNEL = types.Channel(303, "Общий архив", types.ChatPhotoEmpty(), DATE, broadcast=True)
GROUP = types.Channel(
    404, "Документы проекта", types.ChatPhotoEmpty(), DATE, megagroup=True, forum=True
)
CHANNEL_ID = -1000000000303
GROUP_ID = -1000000000404
BYTES = bytes(range(256)) * (BLOCK // 256 + 1024)
JPEG = bytes.fromhex("ffd8ffdb00040000ffd9")


def message(
    message_id=7,
    *,
    file_name="Летний кадр.mp4",
    mime="video/mp4",
    body="Летний сюжет",
    attrs=None,
    protected=False,
    chat=CHANNEL,
    thumb=True,
):
    if attrs is None:
        attrs = [types.DocumentAttributeVideo(620, 1920, 1080)] if mime == "video/mp4" else []
    document = types.Document(
        id=1000 + message_id,
        access_hash=2,
        file_reference=b"test",
        date=DATE,
        mime_type=mime,
        size=len(BYTES),
        dc_id=1,
        attributes=[*attrs, types.DocumentAttributeFilename(file_name)],
        thumbs=[types.PhotoSize("m", 320, 180, len(JPEG))] if thumb else None,
    )
    return SimpleNamespace(
        id=message_id,
        media=types.MessageMediaDocument(document=document),
        document=document,
        photo=None,
        chat=chat,
        date=DATE + timedelta(minutes=message_id),
        sender_id=SENDER.id,
        sender=SENDER,
        message=body,
        noforwards=protected,
        reply_to=None,
    )


def empty_message(message_id):
    return SimpleNamespace(id=message_id, date=DATE + timedelta(minutes=message_id), media=None)


class FakeTelegram:
    def __init__(self, directory: str | None = None, *credentials, **options):
        self.path = Path(directory) if directory else None
        self.connected = False
        self.logged_in = False
        self.two_factor = False
        self.sign_error = None
        self.dialog_error = None
        self.scan_error = None
        self.file_error = None
        self.calls = []
        self.reads = 0
        self.offsets = []
        self.thumbnails = 0
        self.catchups = 0
        self.started = asyncio.Event()
        self.release: asyncio.Event | None = None
        self.stop_at: int | None = None
        self.history = {
            CHANNEL_ID: [
                message(9, file_name="=1+1.pdf", mime="application/pdf", body="PDF"),
                message(8, file_name="Защищённый.mp4", protected=True),
                message(),
                message(
                    6,
                    file_name="Вертикаль.mp4",
                    attrs=[types.DocumentAttributeVideo(35, 720, 1280)],
                ),
                message(5, file_name="Видео как файл.mkv", mime="application/octet-stream"),
                empty_message(4),
            ],
            GROUP_ID: [],
            ACCOUNT.id: [],
            SENDER.id: [],
        }

    def add_event_handler(self, handler, event):
        self.calls.append(("event", handler, event))

    def append(self, message, chat_id=CHANNEL_ID):
        self.history[chat_id].insert(0, message)

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connected = True
        if self.path:
            if self.path.exists() and self.path.read_text() == "authorized":
                self.logged_in = True
            self.path.touch(exist_ok=True)

    async def disconnect(self):
        self.connected = False

    async def catch_up(self):
        self.catchups += 1

    async def get_me(self):
        return ACCOUNT if self.logged_in else None

    async def send_code_request(self, phone):
        return SimpleNamespace(phone_code_hash="never-in-api")

    async def sign_in(self, **data):
        if self.sign_error:
            raise self.sign_error
        if "code" in data:
            if data["code"] != "12345":
                raise errors.PhoneCodeInvalidError(None)
            if self.two_factor:
                raise errors.SessionPasswordNeededError(None)
        if "password" in data and data["password"] != "valid-password":
            raise errors.PasswordHashInvalidError(None)
        self.logged_in = True
        if self.path:
            self.path.write_text("authorized")
        return ACCOUNT

    async def log_out(self):
        self.logged_in = False
        return True

    async def iter_dialogs(self):
        if self.dialog_error:
            raise self.dialog_error
        for id_, entity, title, archived in (
            (CHANNEL_ID, CHANNEL, CHANNEL.title, False),
            (GROUP_ID, GROUP, GROUP.title, True),
            (ACCOUNT.id, ACCOUNT, "Избранное", False),
            (SENDER.id, SENDER, "Марина", False),
        ):
            yield SimpleNamespace(id=id_, entity=entity, name=title, archived=archived)

    async def get_input_entity(self, chat):
        return types.InputPeerChannel(channel_id=404, access_hash=32)

    async def __call__(self, request):
        assert request.peer.channel_id == 404
        query = request.q or ""
        topic = types.ForumTopic(
            id=16,
            date=DATE,
            peer=types.PeerChannel(404),
            title="Релизы",
            icon_color=0,
            top_message=100,
            read_inbox_max_id=0,
            read_outbox_max_id=0,
            unread_count=0,
            unread_mentions_count=0,
            unread_reactions_count=0,
            unread_poll_votes_count=0,
            from_id=types.PeerUser(ACCOUNT.id),
            notify_settings=types.PeerNotifySettings(),
        )
        return SimpleNamespace(
            topics=[topic] if not query or query in topic.title else [], messages=[]
        )

    async def get_messages(self, chat, *, ids=None, limit=None):
        if ids is not None:
            self.reads += 1
            return next((item for item in self.history[chat] if item.id == ids), None)
        return SimpleNamespace(total=len(self.history[chat]))

    async def iter_messages(self, chat, *, limit, offset_id, min_id, wait_time, offset_date=None):
        self.calls.append(("scan", offset_id, min_id, offset_date))
        if self.scan_error:
            error, self.scan_error = self.scan_error, None
            raise error
        yielded = 0
        for item in self.history[chat]:
            if limit is not None and yielded >= limit:
                break
            if item.id <= min_id or (offset_id and item.id >= offset_id):
                continue
            if offset_date and item.date >= offset_date:
                continue
            if self.stop_at == item.id and self.release:
                self.started.set()
                await self.release.wait()
            yield item
            yielded += 1

    async def download_profile_photo(self, chat, *, file):
        return JPEG

    async def download_media(self, message, *, file, thumb):
        self.thumbnails += 1
        return JPEG

    @asynccontextmanager
    async def iter_download(self, media, *, offset, request_size, chunk_size, limit, file_size):
        assert offset % 4096 == 0 and request_size == chunk_size == BLOCK and limit == 1

        async def chunks():
            self.offsets.append(offset)
            if self.file_error:
                error, self.file_error = self.file_error, None
                raise error
            if offset < len(BYTES):
                yield BYTES[offset : offset + BLOCK]

        yield chunks()
