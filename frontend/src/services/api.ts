import {
  DashboardState,
  CommandResponse,
  DatasetMeta,
  SpeechStatusResponse,
  VoiceDiagnostics,
} from '../types/dashboard';

const API_BASE = '/api';

export const api = {
  async createProject(projectName: string = "Untitled Project"): Promise<{ session_id: string; state: DashboardState }> {
    const res = await fetch(`${API_BASE}/project/new`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_name: projectName }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async uploadProjectZip(file: File): Promise<{ session_id: string; message: string; state: DashboardState }> {
    const formData = new FormData();
    formData.append('file', file);
    const res = await fetch(`${API_BASE}/project/upload`, {
      method: 'POST',
      body: formData,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async uploadDataset(sessionId: string, file: File): Promise<{ metadata: DatasetMeta; state: DashboardState; message: string }> {
    const formData = new FormData();
    formData.append('session_id', sessionId);
    formData.append('file', file);
    const res = await fetch(`${API_BASE}/dataset/upload`, {
      method: 'POST',
      body: formData,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async processCommand(
    sessionId: string,
    command: string,
    source: 'text' | 'voice' = 'text',
    contextOverride?: { selected_chart_id?: string | null }
  ): Promise<CommandResponse> {
    const res = await fetch(`${API_BASE}/command/process`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: sessionId,
        command,
        source,
        context_override: contextOverride,
      }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async getSpeechStatus(): Promise<SpeechStatusResponse> {
    const res = await fetch(`${API_BASE}/speech/status`);
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async transcribeAudio(
    audioBlob: Blob,
    filename: string = 'recording.webm',
    language?: string
  ): Promise<{ success: boolean; text: string; details: any; timings_ms?: Record<string, number> }> {
    const formData = new FormData();
    formData.append('file', audioBlob, filename);
    if (language) {
      formData.append('language', language);
    }
    const res = await fetch(`${API_BASE}/command/transcribe`, {
      method: 'POST',
      body: formData,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async executeVoiceAudio(
    sessionId: string,
    audioBlob: Blob,
    filename: string = 'recording.webm',
    language?: string,
    autoExecute: boolean = true,
    selectedChartId?: string | null
  ): Promise<{
    success: boolean;
    transcribed_text: string;
    details: any;
    diagnostics?: VoiceDiagnostics;
    uncertain?: boolean;
    message?: string;
    command_response?: CommandResponse | null;
    timings_ms?: Record<string, number>;
  }> {
    const formData = new FormData();
    formData.append('session_id', sessionId);
    formData.append('file', audioBlob, filename);
    if (language) {
      formData.append('language', language);
    }
    formData.append('auto_execute', String(autoExecute));
    if (selectedChartId) {
      formData.append('selected_chart_id', selectedChartId);
    }
    const res = await fetch(`${API_BASE}/command/voice`, {
      method: 'POST',
      body: formData,
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async applyFilter(sessionId: string, column: string, value: any): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/filter`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, column, value }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async clearFilter(sessionId: string, column?: string): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/filter/clear`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, column }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async removeSlicer(sessionId: string, column: string): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/filter/remove`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, column }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async deleteChart(sessionId: string, chartId: string): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/chart/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, chart_id: chartId }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async updateChart(sessionId: string, chartId: string, updates: { chart_type?: string; title?: string; agg?: string; top_n?: number }): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/chart/update`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, chart_id: chartId, ...updates }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async deleteKPI(sessionId: string, kpiId: string): Promise<{ state: DashboardState }> {
    const res = await fetch(`${API_BASE}/dashboard/kpi/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId, kpi_id: kpiId }),
    });
    if (!res.ok) throw new Error(await res.text());
    return res.json();
  },

  async clearWorkspace(sessionId: string): Promise<void> {
    await fetch(`${API_BASE}/session/clear?session_id=${encodeURIComponent(sessionId)}`, {
      method: 'DELETE',
    });
  },

  getZipExportUrl(sessionId: string): string {
    return `${API_BASE}/project/export/zip?session_id=${encodeURIComponent(sessionId)}`;
  },

  getHtmlExportUrl(sessionId: string): string {
    return `${API_BASE}/project/export/html?session_id=${encodeURIComponent(sessionId)}`;
  },

  getPdfExportUrl(sessionId: string): string {
    return `${API_BASE}/project/export/pdf?session_id=${encodeURIComponent(sessionId)}`;
  }
};

