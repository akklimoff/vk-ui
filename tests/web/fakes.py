from tests.web.im_fixtures import CONVERSATIONS, HISTORY, ME, SENT


class FakeVk:
    me_id = ME

    def __init__(self, token):
        self.archived = frozenset()
        self.calls = []
        self.sent = False

    def archived_peers(self):
        self.calls.append(("archive",))
        return self.archived

    def conversations(self, count=60, offset=0):
        self.calls.append(("conversations", count, offset))
        return CONVERSATIONS

    def changed_dialogs(self, peer_ids):
        self.calls.append(("changed", tuple(peer_ids)))
        return {**CONVERSATIONS, "items": [i for i in CONVERSATIONS["items"] if i["conversation"]["peer"]["id"] in peer_ids]}

    def video_player(self, owner_id, video_id, access_key=""):
        self.calls.append(("video", owner_id, video_id, access_key))
        return f"https://vk.com/video_ext.php?oid={owner_id}&id={video_id}&hash=h"

    def history_page(self, peer_id, count, before_id=None, after_id=None):
        self.calls.append(("history", peer_id, count, before_id) if after_id is None else ("newer", peer_id, count, after_id))
        return {**HISTORY, "items": SENT["items"] + HISTORY["items"]} if self.sent else HISTORY

    def history_around(self, peer_id, message_id, half):
        self.calls.append(("around", peer_id, message_id, half))
        return HISTORY

    def send(self, peer_id, text="", reply_to=None, attachment=""):
        self.calls.append(("send", peer_id, text, reply_to, attachment))
        self.sent = True
        return 503

    def mark_read(self, peer_id):
        self.calls.append(("read", peer_id))

    def delete_message(self, message_id):
        self.calls.append(("delete", message_id))

    def upload_photos(self, peer_id, photos):
        self.calls.append(("photos", peer_id, [ext for _, ext in photos]))
        return [f"photo1_{i}_key" for i, _ in enumerate(photos)]

    def search_conversations(self, query, count):
        self.calls.append(("search", query, count))
        return {"count": 1, "items": [CONVERSATIONS["items"][1]["conversation"]], "profiles": CONVERSATIONS["profiles"]}

    def upload_voice(self, peer_id, data, ext):
        self.calls.append(("voice", peer_id, len(data), ext))
        return "audio_message1_8_abc"
