function startSnow(layer) {
  // Keep the same animation timeline when Streamlit updates the component.
  if (layer.childElementCount) return;
  const count = Math.min(64, Math.max(24, Math.round(innerWidth / 20)));
  for (let i = 0; i < count; i++) {
    const flake = document.createElement("i");
    const duration = 10 + Math.random() * 9;
    flake.style.left = ((i + Math.random()) / count) * 100 + "%";
    flake.style.width = (i % 3 === 0 ? 11 : 3) + Math.random() * 5 + "px";
    flake.style.animationDuration = duration + "s";
    flake.style.animationDelay = -Math.random() * duration + "s";
    layer.append(flake);
  }
}

function scatterSnow(event) {
  // A click covers mouse and touch without triggering during a scrolling gesture.
  if (!event.detail || event.target.closest?.(".st-key-disable_holiday")) return;
  const burst = document.createElement("div");
  burst.className = "snow-burst";
  burst.setAttribute("aria-hidden", "true");
  burst.style.left = event.clientX + "px";
  burst.style.top = event.clientY + "px";
  const offset = Math.random() * Math.PI;
  for (let i = 0; i < 8; i++) {
    const flake = document.createElement("i");
    const angle = offset + i * Math.PI / 4;
    const distance = 35 + Math.random() * 32;
    flake.style.setProperty("--dx", Math.cos(angle) * distance + "px");
    flake.style.setProperty("--dy", Math.sin(angle) * distance + "px");
    burst.append(flake);
  }
  // Attach to the viewport so dialogs and widget reruns don't clip the effect.
  document.body.append(burst);
  burst.addEventListener("animationend", () => burst.remove(), { once: true });
}

export default function ({ parentElement, data }) {
  const layer = parentElement.querySelector(".holiday-snow");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  function sync() {
    if (data.disabled || reduced.matches) {
      layer.replaceChildren();
      document.querySelectorAll(".snow-burst").forEach(burst => burst.remove());
      window.removeEventListener("click", scatterSnow, true);
    } else {
      startSnow(layer);
      window.addEventListener("click", scatterSnow, { capture: true, passive: true });
    }
  }
  sync();
  reduced.addEventListener("change", sync);
  return () => {
    reduced.removeEventListener("change", sync);
    window.removeEventListener("click", scatterSnow, true);
  };
}
