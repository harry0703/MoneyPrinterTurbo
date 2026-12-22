"""ClipCloud price of one image, shown next to the charge confirmation."""

import time

import streamlit as st
from loguru import logger

from app.services import clipcloud, material_billing


def _clipcloud_price(settings, style):
    """Price of one image, checked again after five minutes (the check is free)."""
    cache_key = material_billing.charge_signature("clipcloud_image", settings), style
    cached = st.session_state.get("clipcloud_price")
    if cached and cached["key"] == cache_key and time.monotonic() < cached["expires"]:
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


def render_clipcloud_price(params, settings, *, tr):
    """Show the price of one image and the free images left before consent."""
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
    st.caption(text)
