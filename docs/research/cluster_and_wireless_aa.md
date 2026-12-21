# Virtual Cockpit cluster display and wireless Android Auto: measured facts

Side notes from the same test car, collected while working on Android Auto on the cluster. They are
not needed for the Home Assistant bridge. Measurements were taken with a third-party wireless pack
installed on the head unit and with the owner's own Android Auto app on the phone. This page records
only what was measured from the outside; it does not describe or redistribute that pack.

Confidence tags: **verified on car**, **from firmware**, **inferred**.

## Cluster sink announced by the stock Android Auto stack (USB)

Over a USB connection, the stock `gal` (Google Automotive Link) service announces the cluster
video sink as follows. **verified on car**

| Item | Value |
|---|---|
| Sink resolution | 1920 x 1080 |
| Density | 120 dpi |
| Margins | 480 (width) x 640 (height) |
| Visible area after margins | **1440 x 440** |
| Content insets (left / top / right / bottom) | 545 / 85 / 545 / 60 |

So the phone renders into a 1920 x 1080 frame, of which a 1440 x 440 strip is shown, and the stable
content area inside that strip is further reduced by the insets.

## The panel

- The Virtual Cockpit panel is **1440 x 540**, **12.3 inch** diagonal, about **125 ppi**.
  **verified on car** (the ppi figure is computed from size and resolution)
- The head unit drives the cockpit over **LVDS** (the display manager runs with the `2_lvds`
  configuration). **verified on car**
- Pressing **VIEW** on the steering wheel (switching the cockpit between its layouts) does **not**
  make the car send new insets to the phone. The phone keeps the insets from session start.
  **verified on car**

## Sharpness

A sharpness test pattern photographed on the cockpit suggested that horizontal scaling is 1:1, and
possibly a slight vertical resample somewhere inside the closed pack's video path. This is
**unconfirmed**: camera moiré can produce the same look. **inferred**

## Wireless Android Auto through the head unit's own Wi-Fi

Measured with the pack's wireless Android Auto and the owner's Android Auto app on the phone:

- The car side holds Android Auto **media acknowledgements for 400 to 700 ms**. The phone's audio
  sender therefore runs about two seconds ahead of playback. **verified on car**
- The phone stays in **Wi-Fi power save** on this connection. It is a secondary station interface on
  the phone, and power save cannot be switched off there without root. **verified on car**
- With strict audio pacing on the phone side, these two effects cause audible dropouts. **Tolerant
  audio pacing** in the phone app (allowing more data in flight before throttling) removed the
  dropouts (zero drops after the first seconds in the test). **verified on car**
- The hotspot is 2.4 GHz only, 20 MHz, with WMM off in the stock configuration (see
  [network.md](network.md)). **verified on car**. A busy 2.4 GHz band and the lack of WMM
  priorities probably add to the latency. **inferred**
