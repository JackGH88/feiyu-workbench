"""TikHub 原始响应归一化，移植自同项目平台的数据字段转换，不含平台调用。"""
from typing import Any, Optional
COUNT_KEYS = ("play_count", "comment_count", "digg_count", "share_count", "collect_count", "follower_count")

def _num(source: Any, key: str) -> Optional[int]:
    """供应商没给或结构不符时保留 null，不补零。"""
    if not isinstance(source, dict):
        return None
    value = source.get(key)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value)
    return None


def _first_url(node: Any) -> Optional[str]:
    if isinstance(node, dict):
        urls = node.get("url_list")
        if isinstance(urls, list) and urls:
            return urls[0]
    if isinstance(node, str):
        return node
    return None


def _aweme_item(source: "dict[str, Any]") -> "dict[str, Any]":
    video = source.get("video") if isinstance(source.get("video"), dict) else {}
    author = source.get("author") if isinstance(source.get("author"), dict) else {}
    statistics = source.get("statistics") if isinstance(source.get("statistics"), dict) else {}
    return {
        "id": source.get("aweme_id") or source.get("id"),
        "desc": source.get("desc"),
        "createTime": source.get("create_time"),
        "shareUrl": source.get("share_url"),
        "duration": _num(video, "duration"),
        "cover": _first_url(video.get("cover")),
        "author": {
            "secUid": author.get("sec_uid"),
            "uid": author.get("uid"),
            "nickname": author.get("nickname"),
            "uniqueId": author.get("unique_id"),
            "followerCount": _num(author, "follower_count"),
        },
        "statistics": {key: _num(statistics, key) for key in COUNT_KEYS},
    }


def _business_error(node: Any) -> bool:
    if not isinstance(node, dict):
        return False
    status = node.get("status_code")
    if isinstance(status, bool):
        return False
    if isinstance(status, int):
        return status != 0
    if isinstance(status, str) and status.strip() not in ("", "0"):
        return True
    return False


def normalize(capability: str, payload: Any) -> "dict[str, Any]":
    """把各端点的差异结构收敛成稳定业务字段。"""
    node = payload if isinstance(payload, dict) else {}

    if capability == "profile":
        if _business_error(node):
            return {"kind": "profile", "count": 0, "hasMore": False, "_invalid": True}
        user = node.get("user") if isinstance(node.get("user"), dict) else node
        if not user:
            return {"kind": "profile", "count": 0, "hasMore": False, "profile": None}
        return {
            "kind": "profile",
            "count": 1,
            "hasMore": False,
            "profile": {
                "secUid": user.get("sec_uid"),
                "uid": user.get("uid"),
                "nickname": user.get("nickname"),
                "uniqueId": user.get("unique_id"),
                "signature": user.get("signature"),
                "avatar": _first_url(user.get("avatar_larger")),
                "statistics": {
                    "followerCount": _num(user, "follower_count"),
                    "followingCount": _num(user, "following_count"),
                    "totalFavorited": _num(user, "total_favorited"),
                    "awemeCount": _num(user, "aweme_count"),
                    "playCount": None,
                    "commentCount": None,
                    "diggCount": None,
                    "shareCount": None,
                    "collectCount": None,
                },
            },
        }

    if capability == "video":
        detail = node.get("aweme_detail") if isinstance(node.get("aweme_detail"), dict) else None
        if detail is None and node.get("aweme_id"):
            detail = node
        if not detail:
            return {"kind": "video", "count": 0, "hasMore": False, "video": None}
        return {"kind": "video", "count": 1, "hasMore": False, "video": _aweme_item(detail)}

    if capability == "suggestions":
        words = []
        for entry in node.get("sug_list") or []:
            if isinstance(entry, dict) and entry.get("content"):
                words.append(entry["content"])
            elif isinstance(entry, str) and entry:
                words.append(entry)
        return {"kind": "suggestions", "count": len(words), "hasMore": False, "words": words}

    if capability == "trends":
        inner = node.get("data") if isinstance(node.get("data"), dict) else node
        listing = inner.get("search_list") or []
        items = []
        for entry in listing if isinstance(listing, list) else []:
            if not isinstance(entry, dict):
                continue
            points = entry.get("trends")
            items.append(
                {
                    "word": entry.get("key_word") or entry.get("word"),
                    "score": _num(entry, "search_score"),
                    "trend": points if isinstance(points, list) else [],
                }
            )
        return {
            "kind": "trends",
            "count": len(items),
            "hasMore": False,
            "items": items,
            "total": _num(inner, "total_count"),
        }

    if capability == "low_fans":
        if not isinstance(node.get("data"), list):
            return {"_invalid": True, "count": 0}
        listing = node.get("data") if isinstance(node.get("data"), list) else []
        items = []
        for entry in listing:
            if not isinstance(entry, dict):
                continue
            items.append(
                {
                    "id": entry.get("itemId"),
                    "title": entry.get("title"),
                    "url": entry.get("url"),
                    "cover": entry.get("thumbnail"),
                    "likes": _num(entry, "likes"),
                    "duration": _num(entry, "duration"),
                    "createTime": entry.get("createTime"),
                    "author": {"nickname": entry.get("nickname"), "avatar": entry.get("avatarUrl")},
                    "fans": _num(entry, "fans"),
                    "tags": {
                        "lowFansButHot": entry.get("isLowFansButHot"),
                        "highLikeRate": entry.get("isHighLikeRate"),
                        "highPlayOverRate": entry.get("isHighPlayOverRate"),
                        "highFansRiseRate": entry.get("isHighFansRiseRate"),
                    },
                }
            )
        return {
            "kind": "low_fans",
            "count": len(items),
            "hasMore": False,
            "_upstreamCursor": None,
            "items": items,
            "note": "该能力不支持分页，每次读取一批。",
        }

    if capability == "posts":
        if (_business_error(node) or not isinstance(node.get("aweme_list"), list)
                or any(not isinstance(item, dict) or not item.get("aweme_id") for item in node.get("aweme_list", []))):
            return {"kind": "posts", "count": 0, "hasMore": False, "items": [], "_invalid": True}
        listing = node.get("aweme_list") or []
        items = [_aweme_item(entry) for entry in listing if isinstance(entry, dict)]
        has_more = bool(node.get("has_more"))
        return {
            "kind": "posts",
            "count": len(items),
            "hasMore": has_more,
            "_upstreamCursor": node.get("max_cursor") if has_more else None,
            "items": items,
        }

    # search（V2 结构）
    business = node.get("business_data") or []
    config = node.get("business_config") if isinstance(node.get("business_config"), dict) else {}
    items = []
    for entry in business if isinstance(business, list) else []:
        if not isinstance(entry, dict):
            continue
        inner = entry.get("data") if isinstance(entry.get("data"), dict) else entry
        aweme = inner.get("aweme_info") if isinstance(inner.get("aweme_info"), dict) else None
        if aweme:
            items.append(_aweme_item(aweme))
    next_page = config.get("next_page") if isinstance(config.get("next_page"), dict) else {}
    has_more = bool(config.get("has_more"))
    return {
        "kind": "search",
        "count": len(items),
        "hasMore": has_more,
        "_upstreamCursor": {
            "cursor": next_page.get("cursor"),
            "search_id": next_page.get("search_id") or config.get("search_id") or "",
            "backtrace": config.get("backtrace") or "",
        } if has_more and next_page.get("cursor") is not None else None,
        "items": items,
        "note": "正常无匹配结果也是有效查询。",
    }
