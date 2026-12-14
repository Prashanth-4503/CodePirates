"use client";

import { useEffect, useRef, type CSSProperties } from "react";
import { ProofSprite, type ProofSpriteId } from "./proof-sprite";

type HeroObjectConfig = {
  id: ProofSpriteId;
  size: number;
  anchor: [number, number];
  depth: number;
  rotation: number;
  delay: number;
};

const objects: HeroObjectConfig[] = [
  {
    id: "tile",
    size: 180,
    anchor: [10, 21],
    depth: 1,
    rotation: -9,
    delay: -3.4,
  },
  {
    id: "buddy",
    size: 168,
    anchor: [15, 53],
    depth: 1,
    rotation: 2,
    delay: -5.1,
  },
  {
    id: "gauge",
    size: 130,
    anchor: [11, 84],
    depth: 0.6,
    rotation: -10,
    delay: -1.2,
  },
  {
    id: "coin",
    size: 120,
    anchor: [90, 19],
    depth: 0.6,
    rotation: 13,
    delay: -6.3,
  },
  {
    id: "bubble",
    size: 150,
    anchor: [85, 49],
    depth: 1,
    rotation: 10,
    delay: -2.1,
  },
  {
    id: "bug",
    size: 100,
    anchor: [91, 81],
    depth: 0.3,
    rotation: -16,
    delay: -4.5,
  },
];

function HeroObject({ object }: { object: HeroObjectConfig }) {
  const { id, size, anchor, depth, rotation, delay } = object;
  return (
    <div
      className="home-object"
      data-object={id}
      style={
        {
          "--object-x": anchor[0] + "%",
          "--object-y": anchor[1] + "%",
          "--object-size": size,
          "--object-depth": depth,
          "--pointer-depth": depth === 0.6 ? 2 / 3 : depth === 0.3 ? 1 / 3 : 1,
          "--object-rotation": rotation + "deg",
          "--object-delay": delay + "s",
          "--object-duration": 6 + Math.abs(delay % 4) + "s",
        } as CSSProperties
      }
    >
      <div className="home-object-drift">
        <div className="home-object-pointer">
          <div className="home-object-float">
            <ProofSprite id={id} />
          </div>
        </div>
      </div>
    </div>
  );
}

const trails = [
  { side: "left", path: "M-25 31C38 27 34 99 102 126C218 173 321 11 350 83C390 182 38 258 65 194C89 139 258 247 215 320S14 317 59 388S307 358 291 414S161 471 152 513Q141 582 -24 573" },
  { side: "right", path: "M394 588C257 599 198 542 234 492C298 407 382 450 326 465C251 483 50 402 144 301S351 370 318 308S82 268 66 180C49 89 175 159 228 113Q287 62 391 78" },
  { side: "top", path: "M-22 72C87 53 91 4 132 31S120 103 115 60S271 16 329 51Q388 78 430 20" },
  { side: "bottom", path: "M420 42C343 88 294 43 267 32S213 59 236 65S242 17 179 31S77 78 -20 40" },
];

function FlightPaths() {
  return trails.map(({ side, path }) => (
    <svg
      key={side}
      className={"home-trail home-trail-" + side}
      viewBox={side === "left" || side === "right" ? "0 0 360 615" : "0 0 390 96"}
      preserveAspectRatio="none"
    >
      <path d={path} />
      <path className="home-trail-pulse" pathLength="1" d={path} />
    </svg>
  ));
}

export function HeroScene() {
  const art = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const layer = art.current;
    if (!layer) return;
    const pointer = matchMedia(
      "(pointer: fine) and (prefers-reduced-motion: no-preference)",
    );
    let visible = false;
    let frame = 0;
    let x = 0;
    let y = 0;
    let aimX = 0;
    let aimY = 0;
    let pending: PointerEvent | null = null;

    function render() {
      if (!layer) return;
      frame = 0;
      if (pending) {
        const { left, top, width, height } = layer.getBoundingClientRect();
        const { clientX, clientY } = pending;
        const inside =
          clientX >= left &&
          clientX <= left + width &&
          clientY >= top &&
          clientY <= top + height;
        aimX = inside ? (((clientX - left) / width) * 2 - 1) * 18 : 0;
        aimY = inside ? (((clientY - top) / height) * 2 - 1) * 18 : 0;
        pending = null;
      }
      x += (aimX - x) * 0.08;
      y += (aimY - y) * 0.08;
      layer.style.setProperty("--pointer-x", x.toFixed(2) + "px");
      layer.style.setProperty("--pointer-y", y.toFixed(2) + "px");
      if (Math.abs(x - aimX) + Math.abs(y - aimY) > 0.08) schedule();
    }

    function schedule() {
      if (!frame && visible && !document.hidden && pointer.matches) {
        frame = requestAnimationFrame(render);
      }
    }

    function reset() {
      cancelAnimationFrame(frame);
      frame = x = y = aimX = aimY = 0;
      pending = null;
      layer?.style.removeProperty("--pointer-x");
      layer?.style.removeProperty("--pointer-y");
    }

    function showMotion() {
      if (!layer) return;
      layer.toggleAttribute("data-playing", visible && !document.hidden);
      if (!visible || document.hidden || !pointer.matches) reset();
    }

    function move(event: PointerEvent) {
      if (
        !visible ||
        document.hidden ||
        !pointer.matches ||
        event.pointerType !== "mouse" ||
        window.scrollY > 24
      )
        return;
      pending = event;
      schedule();
    }

    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      showMotion();
    });
    observer.observe(layer);
    window.addEventListener("pointermove", move, { passive: true });
    window.addEventListener("pointerout", leaveWindow);
    window.addEventListener("scroll", endPointerMotion, { passive: true });
    document.addEventListener("visibilitychange", showMotion);
    pointer.addEventListener("change", showMotion);

    function leaveWindow(event: PointerEvent) {
      if (event.relatedTarget === null) reset();
    }

    function endPointerMotion() {
      if (window.scrollY > 24 && (frame || x || y)) reset();
    }

    return () => {
      reset();
      observer.disconnect();
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerout", leaveWindow);
      window.removeEventListener("scroll", endPointerMotion);
      document.removeEventListener("visibilitychange", showMotion);
      pointer.removeEventListener("change", showMotion);
    };
  }, []);

  return (
    <div className="home-hero-art" ref={art} aria-hidden="true">
      <FlightPaths />
      {objects.map((object) => (
        <HeroObject object={object} key={object.id} />
      ))}
    </div>
  );
}
