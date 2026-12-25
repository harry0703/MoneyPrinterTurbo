"""ClipCloud price of one image, shown next to the charge confirmation."""

import time

import streamlit as st
from loguru import logger

from app.services import clipcloud, material_billing


def _clipcloud_price(settings, style):
    """Price of one image (the check is free).

    It is checked again after five minutes, and on every click on Generate, so a
    task is never submitted with an old price.
    """
    cache_key = material_billing.charge_signature("clipcloud_image", settings), style
    cached = st.session_state.get("clipcloud_price")
    submitting = st.session_state.get("generate_video_button", False)
    if (
        cached and not submitting
        and cached["key"] == cache_key and time.monotonic() < cached["expires"]
    ):
        return cached["price"]
    try:
        price = clipcloud.quote_price(style, settings)
    except clipcloud.ClipCloudError as error:
        # Keep the failure too, so a slow network does not delay every rerun.
        logger.warning(f"ClipCloud price check failed: {error}")
        price = None
    st.session_state["clipcloud_price"] = {
        "key": cache_key, "expires": time.monotonic() + 300, "price": price,
    }
    return price


def _shown_price():
    return (st.session_state.get("clipcloud_price") or {}).get("price")


def remember_clipcloud_price(charge_key):
    """Keep the price that was on screen when the charge was confirmed."""
    if st.session_state.get(charge_key):
        st.session_state["clipcloud_confirmed_price"] = {"price": _shown_price()}
    else:
        st.session_state.pop("clipcloud_confirmed_price", None)


def clipcloud_price_got_worse():
    """True if an image may now cost more than when the charge was confirmed.

    Fewer free images count too, and so does a new paid balance, because it is
    used before the free images by default, or a price that is no longer known.
    """
    confirmed = st.session_state.get("clipcloud_confirmed_price")
    if confirmed is None:
        return False
    before, now = confirmed["price"], _shown_price()
    if before is None or now is None:
        return before is not now
    return not (
        now["usd_per_image"] <= before["usd_per_image"]
        and (now["free_images_left"] or 0) >= (before["free_images_left"] or 0)
        and not (now.get("has_paid_balance") and not before.get("has_paid_balance"))
    )


def render_clipcloud_price(params, settings, *, tr):
    """Show the price of one image and how it is paid before consent."""
    if not clipcloud.is_enabled(settings):
        return
    try:
        style = clipcloud.style_for(params.video_aspect, settings)
    except clipcloud.ClipCloudError:
        st.error(tr("Unsupported ClipCloud Style").format(style=settings.get("clipcloud_style")))
        return
    price = _clipcloud_price(settings, style)
    if price is None:
        st.caption(tr("ClipCloud Price Unknown"))
        return
    text = tr("ClipCloud Price").format(style=style, usd=f"{price['usd_per_image']:.4f}")
    if price["free_images_left"] is not None:
        text += " " + tr("ClipCloud Free Images Left").format(count=price["free_images_left"])
    if price.get("has_paid_balance"):
        text += " " + tr("ClipCloud Paid Balance")
    st.caption(text)
