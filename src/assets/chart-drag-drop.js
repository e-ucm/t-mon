/* Native drag/drop support for user-created dashboard charts. */
(function () {
    if (window.__tmonChartDnDInstalled) return;
    window.__tmonChartDnDInstalled = true;

    document.addEventListener('dragstart', function (event) {
        const chart = event.target.closest('[data-chart-index][data-chart-target]');
        if (!chart || chart.getAttribute('draggable') !== 'true') return;
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', JSON.stringify({
            target: chart.dataset.chartTarget,
            index: chart.dataset.chartIndex
        }));
        chart.classList.add('tmon-chart-dragging');
    });

    document.addEventListener('dragend', function (event) {
        const chart = event.target.closest('[data-chart-index][data-chart-target]');
        if (chart) chart.classList.remove('tmon-chart-dragging');
        document.querySelectorAll('.tmon-chart-drop-target').forEach(function (node) {
            node.classList.remove('tmon-chart-drop-target');
        });
    });

    document.addEventListener('dragover', function (event) {
        const chart = event.target.closest('[data-chart-index][data-chart-target]');
        if (!chart || chart.getAttribute('draggable') !== 'true') return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        chart.classList.add('tmon-chart-drop-target');
    });

    document.addEventListener('dragleave', function (event) {
        const chart = event.target.closest('[data-chart-index][data-chart-target]');
        if (chart && !chart.contains(event.relatedTarget)) {
            chart.classList.remove('tmon-chart-drop-target');
        }
    });

    document.addEventListener('drop', function (event) {
        const destination = event.target.closest('[data-chart-index][data-chart-target]');
        if (!destination || destination.getAttribute('draggable') !== 'true') return;
        event.preventDefault();
        destination.classList.remove('tmon-chart-drop-target');
        try {
            const source = JSON.parse(event.dataTransfer.getData('text/plain'));
            if (source.target !== destination.dataset.chartTarget) return;
            if (String(source.index) === String(destination.dataset.chartIndex)) return;
            if (window.dash_clientside && window.dash_clientside.set_props) {
                window.dash_clientside.set_props('chart-position-drop', {
                    data: {
                        target: source.target,
                        source: source.index,
                        destination: destination.dataset.chartIndex,
                        nonce: Date.now()
                    }
                });
            }
        } catch (error) {
            console.warn('Could not reorder dashboard chart', error);
        }
    });
})();
