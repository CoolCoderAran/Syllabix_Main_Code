/* ==========================================================================
   Syllabix — the newsletter form at the end of the landing page and of About. Loaded with `defer` BEFORE Alpine so that the
   component below is registered when Alpine boots.
   ========================================================================== */
(function () {
    'use strict';

    document.addEventListener('alpine:init', function () {

        /* ---- Newsletter ---------------------------------------------------- */
        // Posts to the existing POST /subscribe route (CSRF-protected, responds
        // with a redirect + flash message). We follow the redirect, read the
        // flash text out of the returned page, and show it inline. No reload.
        var EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

        Alpine.data('newsletter', function () {
            return {
                email: '',
                state: 'idle',   // idle | loading | success | error
                message: '',

                reset() {
                    this.email = '';
                    this.state = 'idle';
                    this.message = '';
                },

                async submit(event) {
                    if (this.state === 'loading') return;

                    var email = this.email.trim();
                    if (!EMAIL_RE.test(email)) {
                        this.state = 'error';
                        this.message = 'Enter a valid email address, like you@school.edu.';
                        return;
                    }

                    this.state = 'loading';
                    this.message = '';

                    var form = event.target;
                    var data = new FormData(form);
                    data.set('email', email);

                    try {
                        var res = await fetch(form.getAttribute('action'), {
                            method: 'POST',
                            body: new URLSearchParams(data),
                            credentials: 'same-origin',
                            headers: {
                                'X-Requested-With': 'XMLHttpRequest',
                                'X-CSRF-Token': data.get('csrf_token') || ''
                            }
                        });

                        if (res.status === 403) {
                            this.state = 'error';
                            this.message = 'This page expired. Refresh and try again.';
                            return;
                        }
                        if (!res.ok) {
                            this.state = 'error';
                            this.message = 'That didn\u2019t work. Please try again in a few minutes.';
                            return;
                        }

                        // The route flashes a message and redirects to "/#updates";
                        // the redirected page renders it inside #updates.
                        var html = await res.text();
                        var doc = new DOMParser().parseFromString(html, 'text/html');
                        var node = doc.getElementById('updates');
                        var flash = node ? node.textContent.trim() : '';

                        if (/thanks/i.test(flash)) {
                            this.state = 'success';
                            this.message = 'You\u2019re on the list. The next email goes to ' + email + '.';
                        } else {
                            this.state = 'error';
                            this.message = flash || 'We couldn\u2019t confirm your signup. Please try again.';
                        }
                    } catch (err) {
                        this.state = 'error';
                        this.message = 'Couldn\u2019t reach the server. Check your connection and try again.';
                    }
                }
            };
        });
    });
})();
