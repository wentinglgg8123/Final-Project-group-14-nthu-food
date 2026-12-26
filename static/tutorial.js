const key = "nthu-food:tutorial-hidden";

export default function ({ parentElement, data, setStateValue, setTriggerValue }) {
  const root = parentElement.querySelector(".tutorial-storage");
  if (data === "read") {
    if (root.dataset.checked) return;
    root.dataset.checked = "true";
    let hidden = false;
    try {
      hidden = localStorage.getItem(key) === "true";
    } catch {
      // Private browsing may prohibit storage. Show the tutorial for this visit.
    }
    setStateValue("hidden", hidden);
    return;
  }

  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "不再顯示";
  const message = document.createElement("span");
  message.setAttribute("role", "status");
  root.replaceChildren(button, message);
  button.onclick = () => {
    try {
      localStorage.setItem(key, "true");
      if (localStorage.getItem(key) !== "true") throw new Error("Storage unavailable");
    } catch {
      message.textContent = "瀏覽器無法儲存設定，請按「關閉」暫時關閉。";
      return;
    }
    button.disabled = true;
    setTriggerValue("saved", true);
  };
}
