import { describe, it, expect, beforeEach } from 'vitest';
import {
  formatNumber,
  formatCompact,
  formatRelativeTime,
  formatDateTime,
  parseDay,
  formatDay,
  niceTicks,
  renderChart,
  enhance,
} from '../../job_board/static/js/status.js';

const days = [
  { date: '2026-12-15', count: 1890 },
  { date: '2026-12-16', count: 1544 },
  { date: '2026-12-17', count: 612 },
];

describe('number formatting', () => {
  it('groups digits per locale', () => {
    expect(formatNumber(1234567, 'en-US')).toBe('1,234,567');
    expect(formatNumber(1234567, 'de-DE')).toBe('1.234.567');
    expect(formatNumber(1234567, 'en-IN')).toBe('12,34,567');
  });

  it('keeps full digits below 10,000 and compacts above', () => {
    expect(formatCompact(9999, 'en-US')).toBe('9,999');
    expect(formatCompact(48213, 'en-US')).toBe('48.2K');
    expect(formatCompact(-48213, 'en-US')).toBe('-48.2K');
    expect(formatCompact(1250000, 'en-US')).toBe('1.3M');
  });
});

describe('time formatting', () => {
  const now = new Date('2026-12-17T12:00:00Z');

  it.each([
    ['2026-12-17T11:59:30Z', '30 seconds ago'],
    ['2026-12-17T11:35:00Z', '25 minutes ago'],
    ['2026-12-17T08:00:00Z', '4 hours ago'],
    ['2026-12-16T09:00:00Z', 'yesterday'],
    ['2026-12-03T12:00:00Z', '2 weeks ago'],
    ['2026-12-17T12:00:00Z', 'now'],
  ])('describes %s relative to now', (iso, expected) => {
    expect(formatRelativeTime(new Date(iso), now, 'en-US')).toBe(expected);
  });

  it('uses the locale for relative times', () => {
    expect(formatRelativeTime(new Date('2026-12-17T08:00:00Z'), now, 'de-DE')).toBe('vor 4 Stunden');
  });

  it('formats an absolute date and time', () => {
    expect(formatDateTime(new Date('2026-12-17T08:00:00Z'), 'en-US')).toMatch(/Dec 17, 2026/);
  });

  it('formats UTC days without shifting them', () => {
    const date = parseDay('2026-12-04');
    expect(date.toISOString()).toBe('2026-12-04T00:00:00.000Z');
    expect(formatDay(date, 'en-US')).toBe('Dec 4');
    expect(formatDay(date, 'de-DE')).toBe('4. Dez.');
  });
});

describe('niceTicks', () => {
  it.each([
    [1890, [0, 500, 1000, 1500, 2000]],
    [7, [0, 2, 4, 6, 8]],
    [100, [0, 50, 100]],
    [1, [0, 1]],
    [3, [0, 1, 2, 3]],
    [0, [0, 1]],
  ])('covers %d with clean steps', (max, expected) => {
    expect(niceTicks(max)).toEqual(expected);
  });
});

describe('renderChart', () => {
  let container;

  beforeEach(() => {
    container = document.createElement('div');
    document.body.replaceChildren(container);
  });

  it('draws a column, axis label and accessible name per day', () => {
    renderChart(container, days, 'en-US');

    const bars = container.querySelectorAll('button');
    expect(bars).toHaveLength(3);
    expect(bars[0].getAttribute('aria-label')).toBe('Tue, December 15: 1,890 new jobs');
    expect(bars[2].getAttribute('aria-label')).toBe('Thu, December 17 (so far): 612 new jobs');
    expect(bars[0].firstChild.style.height).toBe('94.5%');
    expect(container.textContent).toContain('2,000');
    expect(container.textContent).toContain('Avg 1,349/day');
    expect(container.textContent).toContain('Dec 15');
  });

  it('labels only today on its cap', () => {
    renderChart(container, days, 'en-US');

    const bars = container.querySelectorAll('button');
    expect(bars[2].textContent).toBe('612');
    expect(bars[0].textContent).toBe('');
  });

  it('shows a tooltip on hover and focus, and hides it after', () => {
    renderChart(container, days, 'en-US');
    const tooltip = container.querySelector('[role="status"]');
    const bars = container.querySelectorAll('button');

    bars[0].dispatchEvent(new Event('pointerenter'));
    expect(tooltip.classList.contains('hidden')).toBe(false);
    expect(tooltip.textContent).toContain('1,890 new jobs');
    bars[0].dispatchEvent(new Event('pointerleave'));
    expect(tooltip.classList.contains('hidden')).toBe(true);

    bars[2].dispatchEvent(new Event('focus'));
    expect(tooltip.textContent).toContain('so far');
    bars[2].dispatchEvent(new Event('blur'));
    expect(tooltip.classList.contains('hidden')).toBe(true);
  });

  it('thins date labels on narrow screens', () => {
    renderChart(container, days.concat(days, days, days), 'en-US');

    const labels = [...container.querySelectorAll('.whitespace-nowrap')].map(node => node.className);
    expect(labels.at(-1)).not.toContain('invisible');
    expect(labels.at(-2)).toContain('invisible lg:visible');
    expect(labels.at(-3)).toContain('invisible sm:visible');
    expect(labels.at(-7)).not.toContain('invisible');
  });

  it('draws nothing without days', () => {
    renderChart(container, [], 'en-US');

    expect(container.childNodes).toHaveLength(0);
  });

  it('compacts axis ticks once the axis reaches 10,000', () => {
    renderChart(container, [{ date: '2026-12-17', count: 18000 }], 'en-US');

    expect(container.textContent).toContain('20K');
  });
});

describe('enhance', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <data value="48213" data-format="compact">48,213</data>
      <data value="1544" data-format="number">1,544</data>
      <time datetime="2026-12-17T08:00:00Z" data-format="relative">4 hours ago</time>
      <div data-chart="daily-new-jobs"></div>
      <script type="application/json" id="daily-new-jobs-data">${JSON.stringify(days)}</script>
    `;
  });

  it('formats numbers, times and draws the chart in the given locale', () => {
    enhance(document, 'de-DE', new Date('2026-12-17T12:00:00Z'));

    const [compact, number] = document.querySelectorAll('data');
    expect(compact.textContent).toBe('48.213');
    expect(compact.title).toBe('48.213');
    expect(number.textContent).toBe('1.544');
    const time = document.querySelector('time');
    expect(time.textContent).toBe('vor 4 Stunden');
    expect(time.title).toContain('2026');
    expect(document.querySelectorAll('[data-chart] button')).toHaveLength(3);
  });

  it('skips the chart when the page has none', () => {
    document.querySelector('[data-chart]').remove();

    enhance(document, 'en-US');

    expect(document.querySelector('data').textContent).toBe('48.2K');
  });
});
