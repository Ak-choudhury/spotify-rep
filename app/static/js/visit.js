/* Visitor statistics: one small request per page seen. No cookies, nothing stored. */
(function () {
  if (navigator.webdriver) return;
  var cur = null, since = 0;
  function end() {
    if (!cur) return;
    var s = Math.round((Date.now() - since) / 1000);
    try { navigator.sendBeacon('/api/visit/' + cur + '/end', new Blob([JSON.stringify({s: s})], {type: 'application/json'})); } catch (e) {}
    cur = null;
  }
  function view(ref) {
    end();
    var app = false;
    try { app = localStorage.getItem('inAndroidApp') === '1' || /[?&]source=android/.test(location.search); } catch (e) {}
    since = Date.now();
    fetch('/api/visit', {method: 'POST', headers: {'Content-Type': 'application/json'}, credentials: 'same-origin',
      body: JSON.stringify({path: location.pathname, ref: ref || '', app: app})})
      .then(function (r) { return r.status === 200 ? r.json() : {}; })
      .then(function (d) { cur = d.id || null; since = Date.now(); }).catch(function () {});
  }
  var push = history.pushState;
  history.pushState = function () {
    var before = location.pathname, r = push.apply(this, arguments);
    if (location.pathname !== before) view('');
    return r;
  };
  addEventListener('popstate', function () { view(''); });
  addEventListener('pagehide', end);
  document.addEventListener('visibilitychange', function () { if (document.visibilityState === 'hidden') end(); });
  view(document.referrer);
})();
