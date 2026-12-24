import { api } from './client';
import type { AlternativesResponse, DependencyRow, Health, HistoryPoint, MonitorOut, NotificationOut, Overview, PackageDetail, PackageRow, Paged, ProjectDetail, ProjectGraph, ProjectHealth, ProjectOut, ScanAccepted, ScanOut } from './types';

type Q = Record<string, string | number | boolean | null | undefined>;

export const getHealth = () => api.get<Health>('/health');
export const getOverview = (signal?: AbortSignal) => api.get<Overview>('/overview', { signal });
export const getProjects = (signal?: AbortSignal) => api.get<{ items: ProjectOut[] }>('/projects', { signal });
export const getProject = (id: string | number, signal?: AbortSignal) => api.get<ProjectDetail>(`/projects/${id}`, { signal });
export const deleteProject = (id: number) => api.del(`/projects/${id}`);
export const rescanProject = (id: number) => api.post<ScanAccepted>(`/projects/${id}/rescan`);
export const getProjectHealth = (id: string | number, signal?: AbortSignal) => api.get<ProjectHealth>(`/projects/${id}/health`, { signal });
export const getDependencies = (id: string | number, query: Q, signal?: AbortSignal) => api.get<Paged<DependencyRow>>(`/projects/${id}/dependencies`, { query, signal });
export const getGraph = (id: string | number, query: Q, signal?: AbortSignal) => api.get<ProjectGraph>(`/projects/${id}/graph`, { query, signal });
export const enableMonitor = (id: number, interval_hours: number) => api.post<MonitorOut>(`/projects/${id}/monitor`, { interval_hours });
export const disableMonitor = (id: number) => api.del<MonitorOut>(`/projects/${id}/monitor`);
export const downloadReport = (id: number, format: 'md' | 'json', name: string) =>
  api.download(`/projects/${id}/report`, `${name.replace(/[^A-Za-z0-9._-]+/g, '-')}-dependency-report.${format}`, { query: { format } });
export const getScan = (id: string | number) => api.get<ScanOut>(`/scans/${id}`);
export const getPackages = (query: Q, signal?: AbortSignal) => api.get<Paged<PackageRow>>('/packages', { query, signal });
export const checkPackage = (ecosystem: string, name: string) => api.post<PackageDetail>('/packages/check', { ecosystem, name });
export const getPackage = (id: string | number, version?: string, signal?: AbortSignal) => api.get<PackageDetail>(`/packages/${id}`, { query: { version }, signal });
export const getPackageHistory = (id: string | number, signal?: AbortSignal) => api.get<{ items: HistoryPoint[] }>(`/packages/${id}/history`, { signal });
export const getAlternatives = (id: string | number, signal?: AbortSignal) => api.get<AlternativesResponse>(`/packages/${id}/alternatives`, { signal });
export const getNotifications = (unread: boolean, signal?: AbortSignal) => api.get<{ items: NotificationOut[] }>('/notifications', { query: { unread: unread ? 'true' : undefined }, signal });
export const markRead = (id: number) => api.post<void>(`/notifications/${id}/read`);
export const markAllRead = () => api.post<void>('/notifications/read-all');

export const ALERTS_CHANGED = 'gd:alerts-changed';
export const alertsChanged = () => window.dispatchEvent(new Event(ALERTS_CHANGED));
