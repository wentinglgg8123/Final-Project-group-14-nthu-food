export default function ({ parentElement, data }) {
  const layer = parentElement.querySelector(".holiday-snow");
  const page = document.documentElement;
  // Streamlit may remount the component during a rerun. A reload creates a new document.
  if (data.disabled) layer.replaceChildren();
  if (page.dataset.nthuSnow) return;
  page.dataset.nthuSnow = "played";
  if (data.disabled || matchMedia("(prefers-reduced-motion: reduce)").matches) return;

  for (let i = 0; i < 32; i++) {
    const flake = document.createElement("i");
    flake.style.left = Math.random() * 100 + "%";
    flake.style.width = 4 + Math.random() * 6 + "px";
    flake.style.animationDuration = 2.6 + Math.random() + "s";
    flake.style.animationDelay = Math.random() * .4 + "s";
    layer.append(flake);
  }
  setTimeout(() => layer.replaceChildren(), 4100);
}
