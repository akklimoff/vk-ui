import json
import re

import pytest
from fastapi.testclient import TestClient

from tests.web.conftest import AUTH
from tests.web.fakes import FakeVk
from tests.web.im_fixtures import CONVERSATIONS, HISTORY, PEER_CHAT, PEER_USER, UPLOADED_VOICE
from web.app import create_app
from web.im.routes import AROUND, HEAD, NEVER_SHOWN, PAGE


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings, vk_factory=FakeVk), follow_redirects=False)


def test_im_page_lists_dialogs(client):
    r = client.get("/im", auth=AUTH)
    assert r.status_code == 200
    assert "лампочки" in r.text and "Аня Иванова" in r.text
    assert "Стикер" in r.text                       # превью последнего сообщения
    assert 'class="unread quiet">2<' in r.text          # беседа в фикстуре без звука
    assert 'href="/im"' in r.text and "Мессенджер" in r.text


def test_im_page_with_sel_renders_chat(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert r.status_code == 200
    assert "ну все тогда" in r.text and "после смены выкину." in r.text
    assert "23 участника" in r.text
    assert 'voice("/im/media?u=https%3A%2F%2Fcdn.example%2Fv.mp3", 20)' in r.text and "0:20" in r.text
    assert "после смены выкину</" in r.text          # расшифровка голосового
    assert "пригласил(а) Аня Иванова" in r.text
    assert 'src="https://cdn.example/st256.png"' in r.text
    assert "выкидывай тогда" in r.text               # цитата ответа
    assert r.text.count('class="im-day"') == 2          # два разных дня в фикстуре


def test_chat_partial_for_htmx_pushes_url(client):
    r = client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert r.headers["HX-Push-Url"] == f"/im?sel={PEER_CHAT}"
    assert "<nav" not in r.text and 'id="messages"' in r.text


def test_dialogs_partial(client):
    r = client.get("/im/dialogs", auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "<li" in r.text and "<nav" not in r.text


def test_poll_returns_only_newer_rows_and_moves_cursor(client):
    r = client.get(f"/im/{PEER_CHAT}/messages?after=500", auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert 'data-id="501"' in r.text and 'data-id="502"' in r.text and 'data-id="500"' not in r.text
    assert 'id="chat-state"' in r.text and 'data-out-read="501"' in r.text


def test_poll_without_news_is_empty(client):
    r = client.get(f"/im/{PEER_CHAT}/messages?after=502", auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "<article" not in r.text


def test_older_page_replaces_sentinel(client):
    r = client.get(f"/im/{PEER_CHAT}/messages?before=499", auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert client.app.state.vk.calls[-1] == ("history", PEER_CHAT, PAGE, 499)
    assert 'class="im-more"' not in r.text                         # страница неполная — старее ничего нет


def test_full_page_keeps_sentinel_on_oldest(client):
    full = {**HISTORY, "items": [{**HISTORY["items"][1], "id": 600 - i} for i in range(PAGE)]}
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: full
    r = client.get(f"/im/{PEER_CHAT}/messages?before=600", auth=AUTH, headers={"HX-Request": "true"})
    assert 'class="im-more"' in r.text and f"before={601 - PAGE}" in r.text
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert 'class="im-more"' in r.text


def chat_items(newest, oldest):
    return [{**HISTORY["items"][1], "id": i} for i in range(newest, oldest - 1, -1)]


def test_jump_to_message_replaces_the_feed_with_a_window_around_it(client):
    vk = client.app.state.vk = FakeVk("t")
    vk.history_around = lambda peer_id, message_id, half: (
        vk.calls.append(("around", peer_id, message_id, half)) or {**HISTORY, "items": chat_items(700, 501)})
    hx = {"HX-Request": "true"}
    r = client.get(f"/im/{PEER_CHAT}/around/600", auth=AUTH, headers=hx)
    assert r.status_code == 200 and vk.calls[-1] == ("around", PEER_CHAT, 600, AROUND)
    assert 'data-id="600"' in r.text and "before=501" in r.text
    assert 'class="im-newer"' in r.text and "since=700" in r.text and "last_from=" in r.text
    assert 'id="chat-state"' in r.text and 'class="im-unread"' not in r.text
    assert client.get(f"/im/{PEER_CHAT}/around/600", auth=AUTH).status_code == 303


def test_window_ending_on_a_service_action_breaks_the_series_of_the_next_page(client):
    vk = client.app.state.vk = FakeVk("t")
    action = {**HISTORY["items"][3], "id": 700}
    vk.history_around = lambda *a: {**HISTORY, "items": [action] + chat_items(699, 501)}
    r = client.get(f"/im/{PEER_CHAT}/around/600", auth=AUTH, headers={"HX-Request": "true"})
    assert "since=700&last_from=0&" in r.text


def test_window_that_reaches_the_newest_message_stays_live(client):
    r = client.get(f"/im/{PEER_CHAT}/around/500", auth=AUTH, headers={"HX-Request": "true"})
    assert 'data-id="502"' in r.text and "before=499" in r.text and 'class="im-newer"' not in r.text


def test_newer_page_continues_the_window_until_the_newest(client):
    hx = {"HX-Request": "true"}
    r = client.get(f"/im/{PEER_CHAT}/messages?since=500&last_from=11&last_ts=1788876120", auth=AUTH, headers=hx)
    assert client.app.state.vk.calls[-1] == ("newer", PEER_CHAT, PAGE, 500)
    assert 'data-id="501"' in r.text and 'data-id="502"' in r.text and 'data-id="500"' not in r.text
    assert 'class="im-newer"' not in r.text and 'class="im-more"' not in r.text
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "items": chat_items(1000 + PAGE, 1001)}
    r = client.get(f"/im/{PEER_CHAT}/messages?since=1000", auth=AUTH, headers=hx)
    assert f"since={1000 + PAGE}" in r.text


def test_back_to_latest_renders_the_head_with_older_edge(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "items": chat_items(600, 601 - HEAD)}
    r = client.get(f"/im/{PEER_CHAT}/messages?latest=1", auth=AUTH, headers={"HX-Request": "true"})
    assert 'data-id="600"' in r.text and f"before={601 - HEAD}" in r.text and 'id="chat-state"' in r.text


def test_send_from_a_window_replaces_the_feed_with_the_head(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "из окна", "after": "300", "latest": "true"},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert r.headers["HX-Retarget"] == "#messages" and r.headers["HX-Reswap"] == "innerHTML"
    assert 'data-id="499"' in r.text and 'data-id="503"' in r.text


def test_chat_polls_only_while_the_feed_is_live(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    poll = r.text.split('id="chat-poll"')[1].split(">")[0]
    assert poll.count("!imDetached()") == 3
    assert "latest: imDetached()" in r.text and '@im-goto.window="goto($event.detail.id)"' in r.text


def test_send_text_appends_sent_message(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "привет из админки", "reply_to": "500", "after": "502"},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    vk = client.app.state.vk
    assert ("send", PEER_CHAT, "привет из админки", 500, "") in vk.calls
    assert 'data-id="503"' in r.text and "привет из админки" in r.text and 'data-id="502"' not in r.text


def test_send_also_renders_messages_that_arrived_since_last_render(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "привет из админки", "after": "500"},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.text.index('data-id="501"') < r.text.index('data-id="502"') < r.text.index('data-id="503"')
    assert 'data-out-read="501"' in r.text


def test_send_empty_is_422(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "   "}, auth=AUTH, headers={"HX-Request": "true"})
    vk = client.app.state.vk
    assert r.status_code == 422 and (vk is None or "send" not in [c[0] for c in vk.calls])


def test_send_vk_error_is_sanitized(client, settings):
    def boom(*a, **k):
        raise RuntimeError(f"bad token {settings.vk_token}")
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.send = boom
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "x"}, auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 422 and settings.vk_token not in r.text and "[скрыто]" in r.text


def test_mark_read_and_delete(client):
    assert client.post(f"/im/{PEER_CHAT}/read", auth=AUTH, headers={"HX-Request": "true"}).status_code == 204
    assert client.post(f"/im/{PEER_CHAT}/messages/501/delete", auth=AUTH, headers={"HX-Request": "true"}).status_code == 200
    calls = client.app.state.vk.calls
    assert ("read", PEER_CHAT) in calls and ("delete", 501) in calls


def test_reply_button_payload_survives_attribute_quoting(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert "@click='$dispatch(\"im-reply\", { id: 501, author: \"" in r.text


def test_send_voice_uploads_then_sends_attachment(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": ""},
                    files={"voice": ("hello.ogg", b"OggS" + b"\0" * 100, "audio/ogg")},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    calls = client.app.state.vk.calls
    assert ("voice", PEER_CHAT, 104, "ogg") in calls
    assert ("send", PEER_CHAT, "", None, "audio_message1_8_abc") in calls


def test_send_mp3_is_converted_before_upload(client, monkeypatch):
    monkeypatch.setattr("web.im.routes.prepare_voice", lambda data, name: b"OggS" + b"\0" * 10)
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "с голосом"},
                    files={"voice": ("hello.mp3", b"ID3\x04" + b"\0" * 100, "audio/mpeg")},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200
    assert ("voice", PEER_CHAT, 14, "ogg") in client.app.state.vk.calls


def test_send_bad_voice_is_422_without_vk_calls(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": ""},
                    files={"voice": ("x.wav", b"RIFF" + b"\0" * 100, "audio/wav")},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 422 and "ogg" in r.text
    vk = client.app.state.vk
    assert vk is None or not [c for c in vk.calls if c[0] in ("voice", "send")]


def test_poll_continues_series_of_same_author(client):
    r = client.get(f"/im/{PEER_CHAT}/messages?after=501&last_from=11&last_ts=1788876200", auth=AUTH, headers={"HX-Request": "true"})
    assert 'class="msg  "' in r.text or 'class="msg "' in r.text        # 502 от Васи без head
    r = client.get(f"/im/{PEER_CHAT}/messages?after=501&last_from=1&last_ts=1788876200", auth=AUTH, headers={"HX-Request": "true"})
    assert 'class="msg head' in r.text


def test_poll_skips_day_chip_when_day_continues(client):
    r = client.get(f"/im/{PEER_CHAT}/messages?after=501&last_from=1&last_ts=1788876200", auth=AUTH, headers={"HX-Request": "true"})
    assert 'class="im-day"' not in r.text


def test_sent_message_continues_own_series(client):
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "ещё", "after": "502", "last_from": "1", "last_ts": "1788876290"},
                    auth=AUTH, headers={"HX-Request": "true"})
    assert 'class="msg  out"' in r.text and 'class="im-day"' not in r.text


def test_empty_chat_shows_placeholder(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {"items": [], "profiles": [], "groups": [], "conversations": []}
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert "Сообщений пока нет" in r.text


def test_send_counts_as_sent_when_only_rendering_fails(client):
    client.app.state.vk = FakeVk("t")

    def rate_limited(*a, **k):
        raise RuntimeError("[6] Too many requests per second")

    client.app.state.vk.history_page = rate_limited
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "ещё", "after": "502"}, auth=AUTH, headers={"HX-Request": "true"})
    assert r.status_code == 200 and json.loads(r.headers["HX-Trigger"])["toast"] == "Отправлено" and "<article" not in r.text
    assert "im-latest" not in json.loads(r.headers["HX-Trigger"])
    r = client.post(f"/im/{PEER_CHAT}/send", data={"text": "ещё", "latest": "true"}, auth=AUTH, headers={"HX-Request": "true"})
    assert json.loads(r.headers["HX-Trigger"]) == {"toast": "Отправлено", "im-latest": True}


def test_im_page_wears_the_vk_shell(client):
    r = client.get("/im", auth=AUTH)
    assert 'class="page-im"' in r.text
    nav = r.text.split('class="vk-nav"')[1].split("</nav>")[0]
    assert 'aria-current="page"' in nav.split("Мессенджер")[0]
    assert '#message_outline_20"' in nav and 'action="/logout"' in nav


def test_home_is_the_messenger(client):
    assert client.get("/", auth=AUTH).headers["location"] == "/im"


def test_dialog_rows_show_mute_icon_ticks_and_short_age(client):
    r = client.get("/im/dialogs", auth=AUTH, headers={"HX-Request": "true"})
    chat, user = r.text.split("<li")[1:]
    assert '#mute_cross_16"' in chat and '#pin_16"' in chat
    assert 'class="att">Стикер' in chat and "Вася:" in chat
    assert '#check_outline_16"' in user and "Вы:" in user     # своё, непрочитанное — одна галочка
    assert '<span class="when"> · ' in user and "pinned-last" in chat and "pinned-last" not in user


def test_empty_state_template_is_on_the_page(client):
    r = client.get("/im", auth=AUTH)
    assert r.text.count("Выберите чат") == 2 and '<template id="im-empty">' in r.text


def test_chat_opening_puts_unread_separator_before_first_unread_incoming(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert r.text.index('data-id="501"') < r.text.index('class="im-unread"') < r.text.index('data-id="502"')
    poll = client.get(f"/im/{PEER_CHAT}/messages?after=500", auth=AUTH, headers={"HX-Request": "true"})
    assert "im-unread" not in poll.text


def test_chat_header_shows_presence_for_users(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "conversations": [CONVERSATIONS["items"][1]["conversation"]]}
    r = client.get(f"/im?sel={PEER_USER}", auth=AUTH)
    assert "была в сети 3 июля" in r.text and "в 09:15" in r.text
    assert '#cancel_24"' in r.text and '#chevron_left_24"' in r.text


def test_only_own_messages_get_a_delete_button(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    own = r.text.split('data-id="501"')[1].split("</article>")[0]
    other = r.text.split('data-id="500"')[1].split("</article>")[0]
    assert "/messages/501/delete" in own and '#delete_outline_24"' in own
    assert "delete" not in other and '#reply_24"' in other
    assert 'class="info"' in own and '#check_double_outline_16"' in own


def test_photo_opens_in_viewer(client):
    photo = {"id": 600, "date": 1788876300, "peer_id": PEER_CHAT, "from_id": 11, "out": 0, "text": "",
             "attachments": [{"type": "photo", "photo": {"sizes": [{"url": "https://cdn.example/p_x.jpg", "width": 604},
                                                                    {"url": "https://cdn.example/p_w.jpg", "width": 1280}]}}]}
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "items": [photo] + HISTORY["items"]}
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert 'data-full="https://cdn.example/p_w.jpg"' in r.text and '@click.prevent="view($el)"' in r.text
    assert """data-sizes='[[604, "https://cdn.example/p_x.jpg"], [1280, "https://cdn.example/p_w.jpg"]]'""" in r.text
    assert 'data-save="/im/media?u=https%3A%2F%2Fcdn.example%2Fp_w.jpg&amp;name=' in r.text
    assert 'src="https://cdn.example/p_x.jpg" width="280" height="280"' in r.text   # у фикстуры нет высоты — квадрат
    assert 'class="im-viewer"' in r.text and 'id="messages" class="im-messages" x-ref="list" data-gallery' in r.text
    assert 'class="im-scroll"' in r.text


def test_forwarded_messages_and_reposts_render_inline(client):
    message = {"id": 601, "date": 1788876300, "peer_id": PEER_CHAT, "from_id": 11, "out": 0, "text": "",
               "attachments": [{"type": "wall", "wall": {
                   "id": 77, "from_id": -5, "to_id": -5, "date": 1788800000, "text": "текст поста",
                   "from": {"id": 5, "name": "Паблик", "photo_50": "https://cdn.example/g5.jpg"}, "attachments": []}}],
               "fwd_messages": [{"from_id": 22, "date": 1788870000, "text": "пересланный текст",
                                 "fwd_messages": [{"from_id": 11, "date": 1788860000, "text": "вложенный"}]}]}
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "items": [message] + HISTORY["items"]}
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    article = r.text.split('data-id="601"')[1].split("</article>")[0]
    assert "Паблик" in article and "текст поста" in article and 'href="https://vk.com/wall-5_77"' in article
    assert article.count('class="fwd"') == 2 and "пересланный текст" in article and "вложенный" in article
    assert 'href="https://vk.com/id22"' in article and "Аня Иванова" in article
    assert ">репост<" not in article and "пересланных<" not in article


def test_media_panel_has_tabs_and_pages_on(client):
    raw = {"items": [{"message_id": 9, "attachment": {"type": "photo", "photo": {"sizes": [
        {"url": "https://cdn.example/t.jpg", "width": 320, "height": 240},
        {"url": "https://cdn.example/full.jpg", "width": 1280, "height": 960}]}}}], "next_from": "9/1"}
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_media = lambda peer_id, media_type, count, start_from="": (
        client.app.state.vk.calls.append(("media", peer_id, media_type, start_from)) or raw)
    hx = {"HX-Request": "true"}
    r = client.get(f"/im/{PEER_CHAT}/media", auth=AUTH, headers=hx)
    assert r.status_code == 200 and 'class="im-media-items photo" data-gallery' in r.text
    assert 'data-full="https://cdn.example/full.jpg"' in r.text and 'src="https://cdn.example/t.jpg"' in r.text
    assert 'data-msg="9"' in r.text
    assert f'hx-get="/im/{PEER_CHAT}/media?type=photo&start_from=9/1"' in r.text
    assert r.text.count('class="im-tabs"') == 1 and ">Голосовые<" in r.text
    more = client.get(f"/im/{PEER_CHAT}/media?start_from=9/1", auth=AUTH, headers=hx)
    assert "im-media-panel" not in more.text and "im-media-items" not in more.text and 'class="tile"' in more.text
    assert client.app.state.vk.calls[-1] == ("media", PEER_CHAT, "photo", "9/1")
    tab = client.get(f"/im/{PEER_CHAT}/media?type=doc&tab=1", auth=AUTH, headers=hx)
    assert "im-tabs" not in tab.text and 'class="im-media-items doc"' in tab.text
    assert client.get(f"/im/{PEER_CHAT}/media?type=wall", auth=AUTH, headers=hx).status_code == 404
    assert client.get(f"/im/{PEER_CHAT}/media", auth=AUTH).status_code == 303


def test_icon_sprite_is_inlined_into_the_page(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert '<use href="#send_24"/>' in r.text and '<symbol id="send_24"' in r.text
    assert "/static/vk-icons.svg" not in r.text
    assert r.text.count("<symbol id=") == len(re.findall(r'<symbol id=', open("web/static/vk-icons.svg").read()))


def test_chat_header_toggles_the_media_panel(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert f'hx-get="/im/{PEER_CHAT}/media" hx-target="#media-slot"' in r.text
    assert "x-show=\"panel === 'media'\"" in r.text


def test_voice_player_renders_wave_bars_and_transcript_toggle(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    voice = r.text.split('class="voice"')[1].split("</article>")[0]
    assert voice.count('rx="1"') == 60                       # 20 с → 60 столбиков
    assert 'id="w500-1"' in voice and 'clip-path="url(#w500-1c)"' in voice
    assert '#play_circle_32"' in voice and '#pause_circle_32"' in voice
    assert 'class="aa"' in voice and "после смены выкину</p>" in voice
    assert "<audio" not in voice and "0:20" in voice


def test_composer_is_a_vk_card_with_icon_buttons(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    form = r.text.split('class="im-composer"')[1].split("</form>")[0]
    assert 'class="box"' in form and '#send_24"' in form and "magic_wand" not in form
    assert '#add_circle_outline_24"' in form and 'placeholder="Сообщение"' in form
    assert ':class="{ ready }"' in form and "✨" not in form
    assert 'class="im-down"' in r.text


def test_composer_has_no_draft_button_and_the_route_is_gone(client):
    page = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH).text
    assert "Черновик от бота" not in page and "/draft" not in page
    assert client.post(f"/im/{PEER_CHAT}/draft", auth=AUTH).status_code in (404, 405)


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 16


def test_photos_go_out_with_the_text_in_one_message(client):
    r = client.post(f"/im/{PEER_CHAT}/send", auth=AUTH, headers={"HX-Request": "true"}, data={"text": "смотри"},
                    files=[("photos", ("a.jpg", JPEG, "image/jpeg")), ("photos", ("b.png", b"\x89PNG\r\n\x1a\n0", "image/png"))])
    assert r.status_code == 200
    calls = client.app.state.vk.calls
    assert ("photos", PEER_CHAT, ["jpg", "png"]) in calls
    assert ("send", PEER_CHAT, "смотри", None, "photo1_0_key,photo1_1_key") in calls


def test_a_non_picture_is_refused_before_anything_is_sent(client):
    r = client.post(f"/im/{PEER_CHAT}/send", auth=AUTH, headers={"HX-Request": "true"}, data={"text": ""},
                    files=[("photos", ("x.jpg", b"%PDF-1.7", "image/jpeg"))])
    assert r.status_code == 422 and "JPEG" in r.text
    vk = client.app.state.vk
    assert vk is None or not [c for c in vk.calls if c[0] in ("send", "photos")]


def test_unchanged_dialog_list_answers_204(client):
    hx = {"HX-Request": "true"}
    first = client.get("/im/dialogs?count=2", auth=AUTH, headers=hx)
    version = first.headers["X-Dialogs-Version"]
    again = client.get(f"/im/dialogs?count=2&v={version}", auth=AUTH, headers=hx)
    assert again.status_code == 204
    assert [c for c in client.app.state.vk.calls if c[0] == "conversations"] == [("conversations", 2 + len(NEVER_SHOWN), 0)]
    assert client.get("/im/dialogs?count=5000", auth=AUTH, headers=hx).status_code == 200


def chats(total):
    """total бесед VK: пачками по offset и count, как отдаёт getConversations."""
    items = [{"conversation": {"peer": {"id": PEER_CHAT + i, "type": "chat", "local_id": 1 + i},
                               "chat_settings": {"title": f"беседа-{i}", "members_count": 3}}}
             for i in range(total)]

    def conversations(count=60, offset=0):
        return {"count": total, "items": items[offset:offset + count], "profiles": [], "groups": []}

    return conversations


def shown_peers(html):
    return [int(p) for p in re.findall(r'<li class="dlg[^"]*" data-peer="(\d+)"', html)]


def test_more_dialogs_page_on_while_vk_has_them(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.conversations = chats(150)
    r = client.get("/im/dialogs", auth=AUTH, headers={"HX-Request": "true"})
    assert len(shown_peers(r.text)) == 60 and 'hx-get="/im/dialogs/more?offset=60"' in r.text
    sentinel = r.text.split('class="dlg-more"')[1].split(">")[0]
    assert 'hx-target="this"' in sentinel and 'hx-swap="outerHTML"' in sentinel
    client.app.state.vk.conversations = chats(62)
    more = client.get("/im/dialogs/more?offset=60", auth=AUTH, headers={"HX-Request": "true"})
    assert "dlg-more" not in more.text and shown_peers(more.text) == [PEER_CHAT + 60, PEER_CHAT + 61]


def test_archived_chats_never_show_in_the_list_and_it_does_not_shrink(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.conversations = chats(150)
    client.app.state.vk.archived = frozenset({PEER_CHAT, PEER_CHAT + 5, PEER_CHAT + 61})
    hx = {"HX-Request": "true"}
    first = shown_peers(client.get("/im/dialogs", auth=AUTH, headers=hx).text)
    assert len(first) == 60 and not set(first) & client.app.state.vk.archived
    r = client.get("/im/dialogs?count=60", auth=AUTH, headers=hx)
    assert shown_peers(r.text) == first and 'hx-get="/im/dialogs/more?offset=63"' in r.text
    more = shown_peers(client.get("/im/dialogs/more?offset=63", auth=AUTH, headers=hx).text)
    assert more[0] == PEER_CHAT + 63 and not set(more) & client.app.state.vk.archived


def test_archived_chats_never_show_in_search_and_never_open(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.archived = frozenset({PEER_USER, PEER_CHAT})
    hx = {"HX-Request": "true"}
    assert "data-peer" not in client.get("/im/dialogs", auth=AUTH, headers=hx).text
    assert "data-peer" not in client.get("/im/dialogs/search?q=аня", auth=AUTH, headers=hx).text
    for url in (f"/im?sel={PEER_CHAT}", f"/im/{PEER_CHAT}", f"/im/{PEER_CHAT}/messages?after=500",
                f"/im/{PEER_CHAT}/media"):
        assert client.get(url, auth=AUTH, headers=hx).status_code == 404, url
    sent = client.post(f"/im/{PEER_CHAT}/send", data={"text": "x"}, auth=AUTH, headers=hx)
    assert sent.status_code == 404 and not [c for c in client.app.state.vk.calls if c[0] in ("send", "history")]
    assert client.get("/im", auth=AUTH).status_code == 200


def test_the_official_vk_account_never_shows(client):
    service = {"conversation": {"peer": {"id": 100, "type": "user", "local_id": 100}},
               "last_message": {"id": 9, "date": 1788876240, "peer_id": 100, "from_id": 100, "out": 0,
                                "text": "Совершён вход в ваш аккаунт", "attachments": []}}
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.conversations = lambda count=60, offset=0: {
        **CONVERSATIONS, "count": 3, "items": [service, *CONVERSATIONS["items"]][offset:offset + count]}
    hx = {"HX-Request": "true"}
    r = client.get("/im/dialogs", auth=AUTH, headers=hx)
    assert shown_peers(r.text) == [PEER_CHAT, PEER_USER] and "Совершён вход" not in r.text
    for url in ("/im?sel=100", "/im/100", "/im/100/messages?after=1", "/im/100/media"):
        assert client.get(url, auth=AUTH, headers=hx).status_code == 404, url


def test_the_archive_is_cached_for_lists_and_chats(client):
    hx = {"HX-Request": "true"}
    client.get("/im/dialogs", auth=AUTH, headers=hx)
    client.get("/im/dialogs", auth=AUTH, headers=hx)
    for _ in range(3):
        client.get(f"/im/{PEER_CHAT}/messages?after=502", auth=AUTH, headers=hx)
    assert client.app.state.vk.calls.count(("archive",)) == 1


def test_search_reaches_chats_beyond_the_loaded_list(client):
    r = client.get("/im/dialogs/search?q=аня", auth=AUTH, headers={"HX-Request": "true"})
    assert "Аня Иванова" in r.text and 'data-peer="22"' in r.text and "data-found" in r.text
    assert ("search", "аня", 20) in client.app.state.vk.calls
    empty = client.get("/im/dialogs/search?q=", auth=AUTH, headers={"HX-Request": "true"})
    assert empty.status_code == 200 and "data-peer" not in empty.text


def test_opening_a_chat_never_marks_it_read(client):
    hx = {"HX-Request": "true"}
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers=hx)
    client.get(f"/im/{PEER_CHAT}/messages?after=500", auth=AUTH, headers=hx)
    assert not [c for c in client.app.state.vk.calls if c[0] == "read"]
    assert f'chat({PEER_CHAT}, 501, 2)' in r.text and 'x-show="unread"' in r.text and "/read-marks" not in r.text


def test_a_refused_send_gives_the_composer_back(client):
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert "sent($event.detail.successful && $event.detail.xhr.status < 300)" in r.text


def test_hovered_chat_opens_from_the_warmed_history(client):
    client.post(f"/im/{PEER_CHAT}/warm", auth=AUTH, headers={"HX-Request": "true"})
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers={"HX-Request": "true"})
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers={"HX-Request": "true"})
    fetched = [c for c in client.app.state.vk.calls if c[0] == "history"]
    assert len(fetched) == 1          # оба открытия взяли прогретое: long poll не видел в чате нового


def test_more_dialogs_stop_at_the_cap(client):
    hx = {"HX-Request": "true"}
    client.get("/im/dialogs/more?offset=180", auth=AUTH, headers=hx)
    asked = [c for c in client.app.state.vk.calls if c[0] == "conversations"]
    assert asked and all(count + offset <= 200 + len(NEVER_SHOWN) for _, count, offset in asked)
    r = client.get("/im/dialogs/more?offset=200", auth=AUTH, headers=hx)
    assert r.status_code == 200 and "dlg" not in r.text
    assert not [c for c in client.app.state.vk.calls if c[0] == "conversations" and c[2] == 200]


def test_warmed_history_is_dropped_once_long_poll_saw_new_messages(client):
    hx = {"HX-Request": "true"}
    client.post(f"/im/{PEER_CHAT}/warm", auth=AUTH, headers=hx)
    client.app.state.inbox.changed()
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers=hx)
    assert len([c for c in client.app.state.vk.calls if c[0] == "history"]) == 2


def test_warmed_history_is_reused_while_nothing_changed(client):
    hx = {"HX-Request": "true"}
    client.post(f"/im/{PEER_CHAT}/warm", auth=AUTH, headers=hx)
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers=hx)
    assert len([c for c in client.app.state.vk.calls if c[0] == "history"]) == 1


def test_voice_with_photos_is_refused_before_any_upload(client):
    r = client.post(f"/im/{PEER_CHAT}/send", auth=AUTH, headers={"HX-Request": "true"},
                    files=[("voice", ("hello.ogg", b"OggS" + b"\0" * 100, "audio/ogg")),
                           ("photos", ("a.jpg", JPEG, "image/jpeg"))])
    assert r.status_code == 422 and "без фото" in r.text
    vk = client.app.state.vk
    assert vk is None or not [c for c in vk.calls if c[0] in ("photos", "voice", "send")]


ROUND = {"id": 610, "date": 1788876300, "peer_id": PEER_CHAT, "from_id": 11, "out": 0, "text": "",
         "attachments": [{"type": "video", "video": {"id": 9, "owner_id": 11, "access_key": "ab12", "type": "video_message",
                                                       "duration": 14, "first_frame": [{"url": "https://cdn.example/f.jpg",
                                                                                        "width": 480, "height": 480}]}}]}


def test_video_message_is_a_circle_that_opens_the_vk_player(client):
    client.app.state.vk = FakeVk("t")
    client.app.state.vk.history_page = lambda *a, **k: {**HISTORY, "items": [ROUND] + HISTORY["items"]}
    r = client.get(f"/im?sel={PEER_CHAT}", auth=AUTH)
    assert 'class="circle"' in r.text and 'hx-get="/im/video/11_9_ab12?back=' in r.text
    assert 'src="https://cdn.example/f.jpg" width="240" height="240"' in r.text and "0:14" in r.text
    assert "msgid%3D610" in r.text                    # «Открыть в VK» ведёт к самому сообщению
    assert 'class="im-player"' in r.text and 'id="player-slot"' in r.text


def test_video_player_comes_from_vk_and_only_for_htmx(client):
    hx = {"HX-Request": "true"}
    r = client.get("/im/video/11_9_ab12?back=https://vk.com/im?sel=1", auth=AUTH, headers=hx)
    assert r.status_code == 200 and '<iframe src="https://vk.com/video_ext.php?oid=11&amp;id=9&amp;hash=h&amp;autoplay=1"' in r.text
    assert 'href="https://vk.com/im?sel=1"' in r.text
    assert ("video", 11, 9, "ab12") in client.app.state.vk.calls
    client.get("/im/video/11_9_ab12", auth=AUTH, headers=hx)
    assert len([c for c in client.app.state.vk.calls if c[0] == "video"]) == 1
    assert client.get("/im/video/11_9_ab12", auth=AUTH).status_code == 404
    assert client.get("/im/video/11_9_zz;rm", auth=AUTH, headers=hx).status_code == 404


def test_a_player_from_a_foreign_host_is_not_embedded(client):
    client.get("/im", auth=AUTH)
    client.app.state.vk.video_player = lambda *a: "https://evil.example/player"
    r = client.get("/im/video/1_2", auth=AUTH, headers={"HX-Request": "true"})
    assert "<iframe" not in r.text and "VK не отдал плеер" in r.text


def test_reading_a_chat_refreshes_its_cached_history(client):
    hx = {"HX-Request": "true"}
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers=hx)
    client.post(f"/im/{PEER_CHAT}/read", auth=AUTH, headers=hx)
    client.get(f"/im/{PEER_CHAT}", auth=AUTH, headers=hx)
    assert len([c for c in client.app.state.vk.calls if c[0] == "history"]) == 2


def test_a_long_poll_change_updates_only_that_dialog(client):
    hx = {"HX-Request": "true"}
    client.get("/im/dialogs?count=2", auth=AUTH, headers=hx)
    client.app.state.inbox.changed([PEER_USER])
    client.get("/im/dialogs?count=2", auth=AUTH, headers=hx)
    asked = [c for c in client.app.state.vk.calls if c[0] in ("conversations", "changed")]
    assert asked == [("conversations", 2 + len(NEVER_SHOWN), 0), ("changed", (PEER_USER,))]


def test_dialog_rows_carry_their_time_for_the_browser_clock(client):
    r = client.get("/im", auth=AUTH)
    assert re.search(r'<time data-ts="1788872640">[^<]+</time>', r.text)
    assert 'data-tz="' in r.text and re.search(r'data-now="\d+"', r.text)
    assert "x-show" not in r.text.split('id="dialog-list"')[1].split("</ul>")[0]
