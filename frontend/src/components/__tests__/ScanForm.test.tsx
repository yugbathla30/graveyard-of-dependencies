import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/preact';
import { ScanForm } from '../ScanForm';

function stubFetch(status = 202, body: unknown = { scan_id: 7, project_id: 3, status: 'queued' }) {
  const fn = vi.fn(async () => ({
    ok: status < 300, status, statusText: '', headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => body, text: async () => JSON.stringify(body),
  }) as unknown as Response);
  vi.stubGlobal('fetch', fn);
  return fn;
}
const file = (name: string, size = 10) => {
  const f = new File(['{}'], name);
  Object.defineProperty(f, 'size', { value: size });
  return f;
};

describe('ScanForm', () => {
  it('validates an empty input without calling the API', async () => {
    const f = stubFetch();
    render(<ScanForm />);
    fireEvent.click(screen.getByRole('button', { name: 'Scan repository' }));
    expect(await screen.findByText('Enter a GitHub repository URL or owner/name.')).toBeInTheDocument();
    expect(f).not.toHaveBeenCalled();
    expect(screen.getByLabelText('GitHub repository')).toHaveAttribute('aria-invalid', 'true');
  });

  it('rejects a non-GitHub URL client-side', async () => {
    const f = stubFetch();
    render(<ScanForm />);
    fireEvent.input(screen.getByLabelText('GitHub repository'), { target: { value: 'https://gitlab.com/a/b' } });
    fireEvent.click(screen.getByRole('button', { name: 'Scan repository' }));
    expect(await screen.findByText(/Only github\.com repositories/)).toBeInTheDocument();
    expect(f).not.toHaveBeenCalled();
  });

  it('posts a valid repository and navigates to the scan page', async () => {
    const f = stubFetch();
    render(<ScanForm />);
    fireEvent.input(screen.getByLabelText('GitHub repository'), { target: { value: 'expressjs/express' } });
    fireEvent.click(screen.getByRole('button', { name: 'Scan repository' }));
    await waitFor(() => expect(window.location.pathname).toBe('/scans/7'));
    const [url, init] = f.mock.calls[0] as any;
    expect(url).toBe('/api/v1/projects/scan');
    expect(JSON.parse(init.body)).toEqual({ repo_url: 'expressjs/express' });
  });

  it('shows the server error under the field', async () => {
    stubFetch(429, { detail: 'Too many scans. Try again in a minute.' });
    render(<ScanForm />);
    fireEvent.input(screen.getByLabelText('GitHub repository'), { target: { value: 'a/b' } });
    fireEvent.click(screen.getByRole('button', { name: 'Scan repository' }));
    expect(await screen.findByText('Too many scans. Try again in a minute.')).toBeInTheDocument();
  });

  it('fills the input from the example button', () => {
    render(<ScanForm showExample />);
    fireEvent.click(screen.getByRole('button', { name: /Use expressjs\/express/ }));
    expect(screen.getByLabelText('GitHub repository')).toHaveValue('expressjs/express');
  });

  it('lists accepted files and reports rejected ones', async () => {
    render(<ScanForm />);
    const input = screen.getByLabelText('Choose manifest files') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [file('package.json'), file('Cargo.toml'), file('requirements.txt', 2_000_000)] } });
    expect(await screen.findByText('package.json')).toBeInTheDocument();
    expect(screen.getByText(/Cargo\.toml/)).toBeInTheDocument();
    expect(screen.getByText(/requirements\.txt.*1 MB/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Upload manifests' })).toBeEnabled();
  });

  it('uploads accepted files as multipart and navigates', async () => {
    const f = stubFetch();
    render(<ScanForm />);
    fireEvent.change(screen.getByLabelText('Choose manifest files'), { target: { files: [file('package.json'), file('pyproject.toml')] } });
    fireEvent.click(await screen.findByRole('button', { name: 'Upload manifests' }));
    await waitFor(() => expect(window.location.pathname).toBe('/scans/7'));
    const init = (f.mock.calls[0] as any)[1];
    expect(init.body).toBeInstanceOf(FormData);
    expect(init.body.getAll('files')).toHaveLength(2);
  });

  it('accepts files dropped on the drop zone', async () => {
    render(<ScanForm />);
    const zone = screen.getByTestId('dropzone');
    fireEvent.drop(zone, { dataTransfer: { files: [file('requirements-dev.txt')] } });
    expect(await screen.findByText('requirements-dev.txt')).toBeInTheDocument();
  });

  it('removes a selected file', async () => {
    render(<ScanForm />);
    fireEvent.change(screen.getByLabelText('Choose manifest files'), { target: { files: [file('package.json')] } });
    fireEvent.click(await screen.findByRole('button', { name: 'Remove package.json' }));
    expect(screen.queryByText('package.json')).toBeNull();
  });
});
