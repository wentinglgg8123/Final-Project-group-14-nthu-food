export default function(component) {
  const {parentElement, data, setTriggerValue} = component;
  const locate = parentElement.querySelector('[data-locate]');
  const clear = parentElement.querySelector('[data-clear]');
  const review = parentElement.querySelector('[data-review]');
  const status = parentElement.querySelector('[data-status]');
  const limit = 12000;
  let current = null;

  function stop() {
    const request = current;
    current = null;
    if (request) {
      clearTimeout(request.timer);
      review.onclick = null;
      if (request.id != null) navigator.geolocation.clearWatch(request.id);
    }
    locate.disabled = false;
    clear.hidden = !data?.active;
    review.hidden = true;
    status.textContent = '';
  }

  function send(event) {
    stop();
    setTriggerValue('event', {...event, nonce: `${Date.now()}-${Math.random()}`});
  }

  // Local separation in metres. Wrap longitude at the antimeridian.
  function closeEnough(a, b) {
    const dy = a.latitude - b.latitude;
    const dx = ((a.longitude - b.longitude + 540) % 360 - 180)
      * Math.cos((a.latitude + b.latitude) * Math.PI / 360);
    return Math.hypot(dx, dy) * 111195 <= 25;
  }

  stop();
  locate.textContent = data?.active ? '⌖ 更新我的位置' : '⌖ 取得我的位置';
  locate.onclick = () => {
    if (!window.isSecureContext) return send({kind:'error', code:'insecure'});
    const geo = navigator.geolocation;
    if (!geo?.watchPosition) return send({kind:'error', code:'unsupported'});

    const request = {started: Date.now()};
    current = request;
    locate.disabled = true;
    clear.hidden = false;
    status.textContent = '請允許定位。最多取樣 12 秒，完成後會請你核對位置。';
    let previous, best, count = 0;

    function finish(code = 'timeout') {
      if (request !== current) return;
      if (best && code !== 'denied') {
        send({kind:'position', ...best, stable:false});
      } else {
        send({kind:'error', code});
      }
    }

    function sample({coords, timestamp}) {
      if (request !== current) return;
      const {latitude, longitude, accuracy} = coords;
      if (![latitude, longitude, accuracy, timestamp].every(Number.isFinite)
          || Math.abs(latitude) > 90 || Math.abs(longitude) > 180 || accuracy < 0
          || timestamp < request.started - 5000 || timestamp > Date.now() + 1000
          || (previous && timestamp <= previous.timestamp)) return;

      const point = {latitude, longitude, accuracy};
      // Only a corroborated pair can pass early. An isolated outlier with a
      // smaller reported radius must not displace the pair.
      if (previous && accuracy > 0 && accuracy <= 30
          && previous.point.accuracy > 0 && previous.point.accuracy <= 30
          && closeEnough(previous.point, point)) {
        const chosen = previous.point.accuracy < accuracy ? previous.point : point;
        send({kind:'position', ...chosen, stable:true});
        return;
      }
      previous = {point, timestamp};
      if (!best?.accuracy || (accuracy > 0 && accuracy <= best.accuracy)) best = point;
      const precision = best.accuracy ? `約 ±${Math.ceil(best.accuracy)} 公尺` : '精度未知';
      status.textContent = `已取樣 ${++count} 次，最佳回報${precision}。正在比對位置…`;
      review.hidden = false;
    }

    review.onclick = () => finish();
    request.timer = setTimeout(finish, limit);
    try {
      const id = geo.watchPosition(sample, error => {
        finish(({1:'denied', 3:'timeout'})[error.code] || 'unavailable');
      }, {enableHighAccuracy:true, timeout:limit, maximumAge:0});
      if (request === current) request.id = id;
      else geo.clearWatch(id);
    } catch {
      finish('unavailable');
    }
  };
  clear.onclick = () => send({kind:'clear'});
  return () => {
    stop();
    locate.onclick = clear.onclick = review.onclick = null;
  };
}
