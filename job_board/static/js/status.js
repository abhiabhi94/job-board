// Status page: locale-aware numbers and times, and the new-jobs chart.
// The server renders plain values as a fallback; this enhances them using
// the browser's languages, so separators, compact suffixes, month names and
// relative times follow the reader's locale.

const COMPACT_FROM = 10000;
const TIME_UNITS = [
    ['year', 365 * 24 * 3600],
    ['month', 30 * 24 * 3600],
    ['week', 7 * 24 * 3600],
    ['day', 24 * 3600],
    ['hour', 3600],
    ['minute', 60],
    ['second', 1],
];

export function formatNumber(value, locales) {
    return new Intl.NumberFormat(locales).format(value);
}

// Full digits below 10,000 (1,284), compact above it (12.9K, 1.2M).
export function formatCompact(value, locales) {
    if (Math.abs(value) < COMPACT_FROM) {
        return formatNumber(value, locales);
    }
    return new Intl.NumberFormat(locales, {
        notation: 'compact',
        maximumFractionDigits: 1,
    }).format(value);
}

export function formatRelativeTime(date, now, locales) {
    const seconds = Math.round((date.getTime() - now.getTime()) / 1000);
    const formatter = new Intl.RelativeTimeFormat(locales, { numeric: 'auto' });
    for (const [unit, size] of TIME_UNITS) {
        if (Math.abs(seconds) >= size || unit === 'second') {
            return formatter.format(Math.round(seconds / size), unit);
        }
    }
}

export function formatDateTime(date, locales) {
    return new Intl.DateTimeFormat(locales, {
        dateStyle: 'medium',
        timeStyle: 'short',
    }).format(date);
}

// Day buckets are UTC dates ("2026-12-16"); format them in UTC so a reader
// west of Greenwich doesn't see every bar shifted back a day.
export function parseDay(isoDate) {
    const [year, month, day] = isoDate.split('-').map(Number);
    return new Date(Date.UTC(year, month - 1, day));
}

export function formatDay(date, locales, options = { day: 'numeric', month: 'short' }) {
    return new Intl.DateTimeFormat(locales, { ...options, timeZone: 'UTC' }).format(date);
}

// Clean axis ticks from 0 up to at least `max`: steps of 1, 2 or 5 x 10^n.
export function niceTicks(max, count = 4) {
    if (max <= 0) {
        return [0, 1];
    }
    const rough = max / count;
    const magnitude = 10 ** Math.floor(Math.log10(rough));
    // Counts are whole numbers, so never step by less than 1.
    const step = Math.max(1, [1, 2, 5, 10].map(m => m * magnitude).find(s => s >= rough));
    const steps = Math.ceil(max / step);
    return Array.from({ length: steps + 1 }, (_, index) => index * step);
}

function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) {
        node.className = className;
    }
    if (text !== undefined) {
        node.textContent = text;
    }
    return node;
}

export function renderChart(container, days, locales) {
    if (days.length === 0) {
        return;
    }
    const counts = days.map(day => day.count);
    const ticks = niceTicks(Math.max(...counts));
    const top = ticks[ticks.length - 1];
    const average = counts.reduce((sum, count) => sum + count, 0) / counts.length;
    const percent = value => `${(value / top) * 100}%`;
    // One style per axis: compact only once the axis reaches 10,000.
    const tickLabel = top >= COMPACT_FROM
        ? value => formatCompact(value, locales)
        : value => formatNumber(value, locales);

    container.replaceChildren();
    const chart = el('div', 'flex gap-3');

    const yAxis = el('div', 'relative w-10 shrink-0 h-48 text-xs text-gray-500 dark:text-gray-400 tabular-nums');
    const plot = el('div', 'relative flex-1 h-48');
    for (const tick of ticks) {
        const label = el('span', 'absolute right-0 translate-y-1/2 leading-none', tickLabel(tick));
        label.style.bottom = percent(tick);
        yAxis.append(label);
        const grid = el('div', 'absolute inset-x-0 border-t border-gray-200 dark:border-gray-700');
        grid.style.bottom = percent(tick);
        plot.append(grid);
    }

    const averageLine = el('div', 'absolute inset-x-0 border-t-[1.5px] border-dashed border-gray-500 dark:border-gray-400 z-10 pointer-events-none');
    averageLine.style.bottom = percent(average);
    const averageLabel = el(
        'span',
        'absolute right-0 bottom-1 px-1 text-xs text-gray-600 dark:text-gray-300 bg-white/80 dark:bg-gray-800/80 rounded',
        `Avg ${formatNumber(Math.round(average), locales)}/day`,
    );
    averageLine.append(averageLabel);
    plot.append(averageLine);

    const tooltip = el('div', 'absolute z-20 hidden -translate-x-1/2 -translate-y-full -mt-2 px-3 py-2 rounded-lg shadow-lg bg-gray-900 dark:bg-gray-100 text-white dark:text-gray-900 text-xs whitespace-nowrap pointer-events-none');
    tooltip.setAttribute('role', 'status');

    const columns = el('div', 'absolute inset-0 flex');
    const xAxis = el('div', 'flex text-xs text-gray-500 dark:text-gray-400 mt-2 ml-[3.25rem]');
    const lastIndex = days.length - 1;
    days.forEach((day, index) => {
        const date = parseDay(day.date);
        const isToday = index === lastIndex;
        const fullDate = formatDay(date, locales, { weekday: 'short', day: 'numeric', month: 'long' });
        const valueText = formatNumber(day.count, locales);

        const band = el('button', 'group relative flex-1 h-full flex items-end justify-center px-0.5 focus:outline-none');
        band.type = 'button';
        band.setAttribute('aria-label', `${fullDate}${isToday ? ' (so far)' : ''}: ${valueText} new jobs`);
        const bar = el('div', 'w-full max-w-6 rounded-t bg-primary transition-opacity group-hover:opacity-80 group-focus-visible:ring-2 group-focus-visible:ring-primary group-focus-visible:ring-offset-2 dark:group-focus-visible:ring-offset-gray-800');
        bar.style.height = percent(day.count);
        band.append(bar);
        if (isToday) {
            const capLabel = el('span', 'absolute left-1/2 -translate-x-1/2 -translate-y-full -mt-1 text-xs font-medium text-gray-900 dark:text-gray-100 tabular-nums', valueText);
            capLabel.style.bottom = percent(day.count);
            band.append(capLabel);
        }

        const show = () => {
            tooltip.replaceChildren(
                el('div', 'text-sm font-semibold tabular-nums', `${valueText} new jobs`),
                el('div', 'opacity-75', `${fullDate}${isToday ? ' · so far' : ''}`),
            );
            tooltip.style.left = `${((index + 0.5) / days.length) * 100}%`;
            tooltip.style.top = `calc(100% - ${percent(day.count)})`;
            tooltip.classList.remove('hidden');
        };
        const hide = () => tooltip.classList.add('hidden');
        band.addEventListener('pointerenter', show);
        band.addEventListener('focus', show);
        band.addEventListener('pointerleave', hide);
        band.addEventListener('blur', hide);
        columns.append(band);

        // Fewer dates on narrower screens so labels don't collide: every
        // third on phones, every second on tablets, all on wide screens.
        const fromToday = lastIndex - index;
        let density = '';
        if (fromToday % 2 === 1) {
            density = ' invisible lg:visible';
        } else if (fromToday % 3 !== 0) {
            density = ' invisible sm:visible';
        }
        const tick = el('span', 'relative flex-1 min-w-0 h-4');
        tick.append(el('span', `absolute left-1/2 -translate-x-1/2 whitespace-nowrap${density}`, formatDay(date, locales)));
        xAxis.append(tick);
    });
    plot.append(columns, tooltip);

    chart.append(yAxis, plot);
    container.append(chart, xAxis);
}

export function enhance(root, locales, now = new Date()) {
    root.querySelectorAll('data[data-format]').forEach(node => {
        const value = Number(node.value);
        if (node.dataset.format === 'compact') {
            node.textContent = formatCompact(value, locales);
            node.title = formatNumber(value, locales);
        } else {
            node.textContent = formatNumber(value, locales);
        }
    });
    root.querySelectorAll('time[data-format="relative"]').forEach(node => {
        const date = new Date(node.dateTime);
        node.textContent = formatRelativeTime(date, now, locales);
        node.title = formatDateTime(date, locales);
    });
    const chart = root.querySelector('[data-chart="daily-new-jobs"]');
    if (chart) {
        const days = JSON.parse(root.querySelector('#daily-new-jobs-data').textContent);
        renderChart(chart, days, locales);
    }
}

// Module scripts run after the document is parsed.
enhance(document, navigator.languages);
