"""Connect the two extra cameras one at a time, without issuing recording commands."""
import asyncio
from camlink.util import log


async def join_extras(app, rig):
    for number, address in enumerate(rig, 1):
        added = False
        for _ in range(150):
            if (not app.want_link.is_set() or app.target != rig[0]
                    or app.registry.rig() != rig):
                return
            if number == 1:
                source = app.status()
                live = (app.link == "on" and source["connected"] and source["fresh"])
            else:
                tile = app.tiles.get(address)
                if not tile:
                    if added or app.link != "on":
                        return  # operator removed a tile or the main feed dropped
                    result = app.add_tile(address)
                    if not result["ok"]:
                        log(result["error"])
                        return
                    added = True
                    await asyncio.sleep(1)
                    continue
                if tile.closing:
                    return
                added = True
                source = tile.snapshot()
                live = source["state"] == "live"
            if live and (source.get("record") or {}).get("state") == "idle" and (
                    source.get("video_age") is not None and source["video_age"] < 2):
                log(f"CAM{number:02d} 已有实时画面")
                break
            await asyncio.sleep(1)
        else:
            log(f"CAM{number:02d} 暂未就绪，请检查机身或在 Multiview 手动添加。")
            return
