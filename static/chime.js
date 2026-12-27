/* The chime of the focus timer: three notes, made in the browser (no audio file), as often as the student wants to hear them.
 *   SPChime.play(60, 2)     volume in percent, how often. Returns false if the browser can't. */
(function () {
    "use strict";
    var APART = 1.3;                    // seconds from one to the next
    function play(volume, times) {
        var loud = 0.3 * Math.max(0, Math.min(100, Number(volume))) / 100, Context = window.AudioContext || window.webkitAudioContext;
        if (!loud) return true;
        try {
            var ctx = new Context(), start = ctx.currentTime;
            for (var n = 0; n < times; n++) [660, 880, 990].forEach(function (freq, i) {
                var osc = ctx.createOscillator(), gain = ctx.createGain(), t = start + n * APART + i * 0.22;
                osc.type = "sine";
                osc.frequency.value = freq;
                gain.gain.setValueAtTime(0.0001, t);
                gain.gain.exponentialRampToValueAtTime(loud + 0.0001, t + 0.03);
                gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.3);
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.start(t);
                osc.stop(t + 0.32);
            });
            setTimeout(function () { ctx.close(); }, (times - 1) * APART * 1000 + 1500);
            return true;
        } catch (e) { return false; }   // no sound device, or the browser wants a click first
    }
    window.SPChime = { play: play };
})();
