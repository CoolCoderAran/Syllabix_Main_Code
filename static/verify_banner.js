/* The buttons of templates/partials/verify_banner.html, on every page of somebody who hasn't confirmed their address yet. */
(function () {
    var root = document.getElementById('spvb');
    if (!root) return;
    var KEY = 'sp_verify_banner_dismissed';
    try { if (sessionStorage.getItem(KEY)) { root.hidden = true; return; } } catch (e) {}

    var form = root.querySelector('form');
    var btn = document.getElementById('spvb-btn');
    var status = document.getElementById('spvb-status');
    var label = btn.textContent;
    var timer = null;

    function say(text, kind) { status.textContent = text; status.className = 'spvb-status' + (kind ? ' ' + kind : ''); }

    function cooldown(seconds) {
        clearInterval(timer);
        var left = Math.max(1, Math.ceil(seconds));
        btn.disabled = true;
        (function tick() {
            btn.textContent = 'Resend in ' + left + 's';
            if (left-- <= 0) { clearInterval(timer); btn.disabled = false; btn.textContent = label; return; }
        })();
        timer = setInterval(function () {
            btn.textContent = 'Resend in ' + left + 's';
            if (left-- <= 0) { clearInterval(timer); btn.disabled = false; btn.textContent = label; }
        }, 1000);
    }

    form.addEventListener('submit', function (e) {
        e.preventDefault();
        if (btn.disabled) return;
        btn.disabled = true;
        btn.innerHTML = '<span class="spvb-spin" aria-hidden="true"></span> Sending';
        say('');
        fetch(root.getAttribute('data-endpoint'), {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-Token': root.getAttribute('data-csrf'), 'Accept': 'application/json' }
        }).then(function (res) {
            return res.json().catch(function () { return {}; }).then(function (data) { return { res: res, data: data }; });
        }).then(function (r) {
            if (r.res.ok && r.data.success) {
                say(r.data.message || 'Sent.', 'ok');
                if (r.data.verified) { setTimeout(function () { root.hidden = true; }, 1800); btn.disabled = false; btn.textContent = label; return; }
                cooldown(60);
            } else if (r.res.status === 429) {
                say(r.data.error || 'Please wait a moment before trying again.', 'err');
                cooldown(r.data.retry_after || 60);
            } else {
                say(r.data.error || 'Could not send right now. Try again soon.', 'err');
                btn.disabled = false; btn.textContent = label;
            }
        }).catch(function () {
            say('Could not reach the server. Check your connection.', 'err');
            btn.disabled = false; btn.textContent = label;
        });
    });

    document.getElementById('spvb-x').addEventListener('click', function () {
        root.hidden = true;
        try { sessionStorage.setItem(KEY, '1'); } catch (e) {}
    });
})();
