import { describe, it, expect, beforeEach, vi } from 'vitest';
import { copyFrom, enhance } from '../../job_board/static/js/connect.js';

describe('copy buttons', () => {
  beforeEach(() => {
    document.body.innerHTML = `
      <code id="mcp-url">  https://job-board.xyz/mcp  </code>
      <button type="button" data-copy-target="mcp-url">Copy</button>`;
  });

  it('copies the target text and restores the label', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const restore = [];
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(fn => restore.push(fn));
    const button = document.querySelector('button');

    await copyFrom(button);

    expect(writeText).toHaveBeenCalledWith('https://job-board.xyz/mcp');
    expect(button.textContent).toBe('Copied');
    restore.forEach(fn => fn());
    expect(button.textContent).toBe('Copy');
  });

  it('restores the original label after a second quick click', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    const restore = [];
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(fn => restore.push(fn));
    const button = document.querySelector('button');

    await copyFrom(button);
    await copyFrom(button);

    expect(button.textContent).toBe('Copied');
    restore.at(-1)();
    expect(button.textContent).toBe('Copy');
  });

  it('selects the text when the clipboard is unavailable', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(() => {});
    const button = document.querySelector('button');

    await copyFrom(button);

    expect(button.textContent).toBe('Selected, copy it');
    expect(document.getSelection().toString().trim()).toBe('https://job-board.xyz/mcp');
  });

  it('wires up every copy button', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true });
    vi.spyOn(globalThis, 'setTimeout').mockImplementation(() => {});

    enhance(document);
    document.querySelector('button').click();
    await Promise.resolve();

    expect(writeText).toHaveBeenCalledWith('https://job-board.xyz/mcp');
  });
});
