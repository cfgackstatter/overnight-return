(function () {
    var pending = false;

    function resizeChart() {
        if (pending) return;
        pending = true;
        requestAnimationFrame(function () {
            pending = false;
            var wrap = document.querySelector(".graph-wrap");
            var plot = document.querySelector("#perf-graph .js-plotly-plot");
            if (!wrap || !plot || !window.Plotly) return;
            var height = Math.max(120, Math.floor(wrap.clientHeight - 4));
            if (Math.abs((plot._fullLayout && plot._fullLayout.height) - height) < 2) return;
            window.Plotly.relayout(plot, { height: height, autosize: true });
        });
    }

    window.addEventListener("resize", resizeChart);
    new MutationObserver(resizeChart).observe(document.documentElement, {
        childList: true,
        subtree: true,
    });
    window.addEventListener("load", resizeChart);
})();
