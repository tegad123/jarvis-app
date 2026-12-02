"""Settings → Team, the sidebar's channel categories, and Settings → Channels.

WHO MAY DO WHAT
    owner   invites admins and members, changes anyone's role, switches any
            admin's or member's features, turns anyone's access off.
    admin   invites members, switches members' features, turns members off.
            Never touches the owner, another admin, or themself.
    owner and admin both read and set "Members can use email and calendar"
            (app/member_access.py), one switch for the whole team.
    member  nothing here.
    operator (break-glass) nothing here: it looks, it does not grant.

The owner's own features are always on and the owner cannot be turned off,
so the account can never lock itself out (accounts.set_role keeps the last
owner too).
"""
from typing import Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import accounts, auth, broker, config, member_access
from . import channels as channels_mod
from . import threads as threads_mod

router = APIRouter(prefix="/api/team")
categories_router = APIRouter(prefix="/api/categories")
channels_router = APIRouter(prefix="/api/channels")


def _manager(sess: dict) -> dict:
    auth.require_person(sess)
    if auth.role_of(sess) not in ("owner", "admin"):
        raise HTTPException(status_code=403, detail="Only an admin or the owner can manage the team.")
    return sess


def _may_manage(sess: dict, target: dict) -> None:
    """Owner manages everyone but the owner role's own guards; an admin
    manages members only."""
    me = auth.person_of(sess)
    if target["person_key"] == me:
        raise HTTPException(status_code=403, detail="You can't change your own access.")
    if target["role"] == "owner":
        raise HTTPException(status_code=403, detail="Nobody can change the owner's access.")
    if auth.role_of(sess) != "owner" and target["role"] != "member":
        raise HTTPException(status_code=403, detail="Only the owner can change an admin's access.")


class InviteBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., min_length=3, max_length=320)
    role: str = Field("member", pattern="^(admin|member)$")
    title: str = Field("", max_length=80)


class PersonPatch(BaseModel):
    role: Optional[str] = Field(None, pattern="^(admin|member)$")
    disabled: Optional[bool] = None
    features: Optional[Dict[str, bool]] = None


@router.get("")
def get_team(sess: dict = Depends(auth.current_session)):
    _manager(sess)
    return {"people": accounts.team(), "features": list(accounts.FEATURES),
            "feature_labels": accounts.FEATURE_LABELS,
            "can_invite_admins": auth.role_of(sess) == "owner",
            "invites_ready": accounts.team_file() is not None,
            "member_access": member_access.settings()}


class MemberAccessBody(BaseModel):
    members_can_use_email_calendar: bool


@router.get("/member-access")
def get_member_access(sess: dict = Depends(auth.current_session)):
    _manager(sess)
    return member_access.settings()


@router.put("/member-access")
def put_member_access(body: MemberAccessBody, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    try:
        return {"ok": True, **member_access.set_on(body.members_can_use_email_calendar, auth.person_of(sess))}
    except member_access.NotSupported as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.get("/directory")
def get_directory(sess: dict = Depends(auth.current_session)):
    """Everyone on the team, for anyone signed in: the names in a channel, the
    people an admin can add to one, the names an @ can reach.

    Three fields, no emails, no roles. It includes someone invited by email
    who has not signed in yet, so they never show as a raw key."""
    return {"people": [{"person_key": p["person_key"], "name": p["name"], "title": p["title"]}
                       for p in channels_mod.directory().values() if not p["disabled"]]}


@router.post("/invite", status_code=201)
def post_invite(body: InviteBody, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    if body.role == "admin" and auth.role_of(sess) != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can invite an admin.")
    try:
        acct = accounts.invite(body.name, body.email, body.role, by=auth.person_of(sess), title=body.title)
    except accounts.AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    person = next(p for p in accounts.team() if p["person_key"] == acct["person_key"])
    inviter = accounts.get(auth.person_of(sess)) or {}
    origin = config.public_origin() or ""
    status, content = broker.send_team_invite(
        person.get("email") or body.email, person["full_name"] or person["name"], body.role, origin,
        inviter.get("name") or "Your team", person["person_key"],
    )
    emailed = status == 200
    return {"ok": True, "person": person, "emailed": emailed,
            "email_error": None if emailed else (content.get("detail") or "The invitation email was not sent.")}


@router.patch("/{person_key}")
def patch_person(person_key: str, body: PersonPatch, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    target = accounts.get(person_key)
    if target is None:
        raise HTTPException(status_code=404, detail="No such person on the team.")
    _may_manage(sess, target)
    if body.role is not None and auth.role_of(sess) != "owner":
        raise HTTPException(status_code=403, detail="Only the owner can change someone's role.")
    unknown = set(body.features or {}) - set(accounts.FEATURES)
    if unknown:
        raise HTTPException(status_code=422, detail=f"Unknown feature: {', '.join(sorted(unknown))}.")
    by = auth.person_of(sess)
    try:
        if body.role is not None:
            accounts.set_role(person_key, body.role)
        for feature, on in (body.features or {}).items():
            accounts.set_feature(person_key, feature, on, by=by)
        if body.disabled is not None:
            accounts.set_disabled(person_key, body.disabled)
    except accounts.AccountError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return {"ok": True, "person": next(p for p in accounts.team() if p["person_key"] == person_key)}


# ── categories ───────────────────────────────────────────────────────────────

class CategoryBody(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)


class CategoryPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=60)
    position: Optional[int] = Field(None, ge=0, le=1000)


@categories_router.get("")
def get_categories(sess: dict = Depends(auth.current_session)):
    """Every section, for anyone signed in. A section's name is structure; the
    channels inside it are still only the ones this person was added to."""
    return {"categories": threads_mod.categories()}


@categories_router.post("", status_code=201)
def post_category(body: CategoryBody, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    try:
        return {"ok": True, "category": threads_mod.create_category(body.name, auth.person_of(sess))}
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@categories_router.patch("/{category_id}")
def patch_category(category_id: str, body: CategoryPatch, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    try:
        return {"ok": True, "category": threads_mod.update_category(category_id, body.name, body.position)}
    except threads_mod.CategoryNotFound:
        raise HTTPException(status_code=404, detail="No such category.")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@categories_router.delete("/{category_id}")
def delete_category(category_id: str, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    try:
        moved = threads_mod.delete_category(category_id)
    except threads_mod.CategoryNotFound:
        raise HTTPException(status_code=404, detail="No such category.")
    return {"ok": True, "channels_ungrouped": moved}


# ── Settings → Channels ──────────────────────────────────────────────────────

class ChannelSettings(BaseModel):
    jarvis_replies: str = Field(..., pattern="^(mention|every)$")


@channels_router.get("/settings")
def get_channel_settings(sess: dict = Depends(auth.current_session)):
    """Readable by anyone signed in: the composer says how to reach Jarvis."""
    return {**channels_mod.settings(), "can_change": auth.role_of(sess) in ("owner", "admin")}


@channels_router.put("/settings")
def put_channel_settings(body: ChannelSettings, sess: dict = Depends(auth.current_session)):
    _manager(sess)
    return {"ok": True, **channels_mod.set_mode(body.jarvis_replies, auth.person_of(sess)), "can_change": True}
