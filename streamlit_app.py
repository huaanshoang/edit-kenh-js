import base64
import json
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import pandas as pd
import requests
import streamlit as st
import yt_dlp

st.set_page_config(page_title="Edit kenh_yt.json", page_icon="📺", layout="wide")


def secret(key, default=""):
    try:
        return st.secrets.get(key, default)
    except FileNotFoundError:
        return default


TOKEN = secret("GITHUB_TOKEN")
REPO = secret("GITHUB_REPO")  # dạng "user/repo"
BRANCH = secret("GITHUB_BRANCH", "main")
PATH = secret("GITHUB_PATH", "kenh_yt.json")


# ---------- GitHub ----------
def gh_request(method, **kwargs):
    headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {TOKEN}"}
    url = f"https://api.github.com/repos/{REPO}/contents/{PATH}"
    return requests.request(method, url, headers=headers, timeout=20, **kwargs)


def load_file():
    r = gh_request("GET", params={"ref": BRANCH})
    r.raise_for_status()
    info = r.json()
    text = base64.b64decode(info["content"]).decode("utf-8-sig")
    return json.loads(text), info["sha"]


def to_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def save_file(data, sha):
    body = {
        "message": f"Cập nhật {PATH} từ Streamlit",
        "content": base64.b64encode(to_json(data).encode("utf-8")).decode(),
        "sha": sha,
        "branch": BRANCH,
    }
    return gh_request("PUT", json=body)


# ---------- YouTube ----------
def yt_get(url):
    r = requests.get(
        url,
        headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "vi,en;q=0.8"},
        cookies={"CONSENT": "YES+1", "SOCS": "CAI"},
        timeout=20,
    )
    r.raise_for_status()
    return r.text


def ydl_info(url):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "playlist_items": "0",  # chỉ lấy thông tin kênh, không duyệt video
        "noplaylist": True,
        "ignore_no_formats_error": True,
        "socket_timeout": 20,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        return ydl.extract_info(url, download=False)


def channel_from_url(url):
    """Trả về (tên kênh, id kênh) từ link kênh, video, playlist, @handle hoặc ID."""
    url = url.strip()
    if re.fullmatch(r"UC[\w-]{22}", url):
        url = f"https://www.youtube.com/channel/{url}"
    elif url.startswith("@"):
        url = f"https://www.youtube.com/{url}"
    elif not url.startswith("http"):
        url = "https://" + url

    host = (urlparse(url).hostname or "").lower()
    if not (host in ("youtu.be", "youtube.com") or host.endswith(".youtube.com")):
        raise ValueError("Đây không phải link YouTube.")

    try:
        try:
            info = ydl_info(url)
        except yt_dlp.utils.DownloadError:
            # Video bị chặn bot: hỏi oEmbed để lấy link kênh rồi thử lại
            r = requests.get("https://www.youtube.com/oembed",
                             params={"url": url, "format": "json"}, timeout=20)
            if not r.ok:
                raise
            info = ydl_info(r.json()["author_url"])
    except yt_dlp.utils.DownloadError as e:
        raise ValueError(f"yt-dlp không đọc được link: {e}") from e

    cid = info.get("channel_id")
    if not cid or not re.fullmatch(r"UC[\w-]{22}", cid):
        raise ValueError("Không tìm thấy ID kênh trong link này.")
    return info.get("channel") or info.get("uploader") or cid, cid


def latest_videos(cid, limit=5):
    xml = yt_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entries = ET.fromstring(xml.encode("utf-8")).findall("a:entry", ns)[:limit]
    return [(e.find("a:title", ns).text, e.find("a:link", ns).get("href")) for e in entries]


# ---------- Trạng thái ----------
ss = st.session_state


def reload_data():
    data, sha = load_file()
    ss.data, ss.sha = data, sha
    ss.saved = to_json(data)
    ss.ver = ss.get("ver", 0) + 1  # làm mới bảng, bỏ các ô đã tích


def apply_change(new_data, message):
    ss.data = new_data
    ss.ver += 1
    ss.msg = message
    st.rerun()


# ---------- Hộp thoại ----------
@st.dialog("Thêm kênh từ URL YouTube")
def add_dialog():
    url = st.text_input("Link kênh, link video, @handle hoặc ID kênh")
    tabs = st.multiselect(
        "Ghi chú sau tên kênh",
        ["videos", "shorts", "streams", "playlists"],
        default=["videos", "playlists"],
    )
    if st.button("Lấy thông tin kênh", disabled=not url):
        try:
            with st.spinner("Đang lấy thông tin..."):
                name, cid = channel_from_url(url)
            ss.found = {"url": url, "name": name, "id": cid}
        except (requests.RequestException, ValueError) as e:
            ss.pop("found", None)
            st.error(f"Lỗi: {e}")

    found = ss.get("found")
    if found and found["url"] == url:
        suffix = f"  ({', '.join(tabs)})" if tabs else ""
        name = st.text_input("Tên kênh", found["name"] + suffix)
        st.code(found["id"], language=None)
        if any(c["id"] == found["id"] for c in ss.data):
            st.warning("Kênh này đã có trong danh sách.")
        elif st.button("Thêm vào danh sách", type="primary", disabled=not name.strip()):
            ss.pop("found")
            apply_change(ss.data + [{"name": name.strip(), "id": found["id"]}], "Đã thêm kênh.")


@st.dialog("Xem kênh đã chọn", width="large")
def view_dialog(indexes):
    for i in indexes:
        ch = ss.data[i]
        base = f"https://www.youtube.com/channel/{ch['id']}"
        st.subheader(ch["name"])
        c1, c2, c3 = st.columns(3)
        c1.link_button("Mở kênh", base)
        c2.link_button("Videos", base + "/videos")
        c3.link_button("Playlists", base + "/playlists")
        try:
            for title, link in latest_videos(ch["id"]):
                st.markdown(f"- [{title.replace('[', '(').replace(']', ')')}]({link})")
        except (requests.RequestException, ET.ParseError):
            st.caption("Không tải được danh sách video mới.")


@st.dialog("Sửa tên kênh")
def rename_dialog(i):
    name = st.text_input("Tên mới", ss.data[i]["name"])
    if st.button("Đổi tên", type="primary", disabled=not name.strip()):
        new_data = [dict(c) for c in ss.data]
        new_data[i]["name"] = name.strip()
        apply_change(new_data, "Đã đổi tên kênh.")


@st.dialog("Xóa kênh")
def delete_dialog(indexes):
    for i in indexes:
        st.write(f"• {ss.data[i]['name']}")
    if st.button(f"Xóa {len(indexes)} kênh", type="primary"):
        new_data = [c for i, c in enumerate(ss.data) if i not in indexes]
        apply_change(new_data, "Đã xóa kênh.")


# ---------- Giao diện ----------
st.title("Edit kenh_yt.json")

if not TOKEN or not REPO:
    st.error("Thiếu GITHUB_TOKEN hoặc GITHUB_REPO trong .streamlit/secrets.toml")
    st.stop()

if "data" not in ss:
    try:
        reload_data()
    except (requests.RequestException, ValueError, KeyError) as e:
        st.error(f"Không đọc được {PATH} từ GitHub: {e}")
        st.stop()

if "msg" in ss:
    st.success(ss.pop("msg"))

df = pd.DataFrame(
    [
        {"Chon": False, "Stt": n, "TenKenh": c["name"], "IdKenh": c["id"], "Xoa": False}
        for n, c in enumerate(ss.data, 1)
    ],
    columns=["Chon", "Stt", "TenKenh", "IdKenh", "Xoa"],
)

edited = st.data_editor(
    df,
    key=f"table_{ss.ver}",
    hide_index=True,
    width="stretch",
    disabled=["Stt", "TenKenh", "IdKenh"],
    column_config={
        "Chon": st.column_config.CheckboxColumn(width="small"),
        "Stt": st.column_config.NumberColumn(width="small"),
        "TenKenh": st.column_config.TextColumn(width="large"),
        "Xoa": st.column_config.CheckboxColumn(width="small"),
    },
)

chosen = [int(i) for i in edited.index[edited["Chon"].astype(bool)]]
to_delete = [int(i) for i in edited.index[edited["Xoa"].astype(bool)]]
changed = to_json(ss.data) != ss.saved

if changed:
    st.warning("Có thay đổi chưa lưu lên GitHub.")

b1, b2, b3, b4, b5, b6 = st.columns(6)

if b1.button("Thêm kênh từ URL", width="stretch"):
    ss.pop("found", None)
    add_dialog()

if b2.button("Xem kênh chọn", width="stretch", disabled=not chosen):
    view_dialog(chosen)

if b3.button("Sửa tên kênh", width="stretch", disabled=len(chosen) != 1,
             help="Tích đúng 1 kênh ở cột Chon"):
    rename_dialog(chosen[0])

if b4.button("Xóa kênh", width="stretch", disabled=not to_delete,
             help="Tích các kênh ở cột Xoa"):
    delete_dialog(to_delete)

if b5.button("Lưu cập nhật", width="stretch", type="primary", disabled=not changed):
    try:
        r = save_file(ss.data, ss.sha)
        if r.ok:
            ss.sha = r.json()["content"]["sha"]
            ss.saved = to_json(ss.data)
            ss.msg = "Đã lưu lên GitHub."
            st.rerun()
        elif r.status_code == 409:
            st.error("Tệp trên GitHub đã bị sửa ở nơi khác. Hãy tải xuống bản đang sửa, rồi bấm Tải lại.")
        else:
            st.error(f"Lưu thất bại ({r.status_code}): {r.json().get('message')}")
    except requests.RequestException as e:
        st.error(f"Lỗi mạng: {e}")

b6.download_button("Tải xuống", to_json(ss.data), "kenh_yt.json",
                   "application/json", width="stretch")

if st.button("Tải lại từ GitHub (bỏ thay đổi chưa lưu)"):
    try:
        reload_data()
        st.rerun()
    except (requests.RequestException, ValueError, KeyError) as e:
        st.error(f"Không tải lại được: {e}")
