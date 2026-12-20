{{- define "ai-pulse.name" -}}ai-pulse{{- end -}}

{{- define "ai-pulse.labels" -}}
app.kubernetes.io/name: {{ include "ai-pulse.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | default .Chart.AppVersion | trunc 63 | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
environment: {{ .Values.environment }}
{{- end -}}

{{- define "ai-pulse.selectorLabels" -}}
app.kubernetes.io/name: {{ include "ai-pulse.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "ai-pulse.image" -}}
{{- if not .Values.image.tag -}}{{- fail "image.tag is required (CI sets it to the git SHA)" -}}{{- end -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end -}}
