{{- define "rag-api.name" -}}{{ .Chart.Name }}{{- end -}}
{{- define "rag-api.labels" -}}
app.kubernetes.io/name: {{ include "rag-api.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Values.image.tag | quote }}
{{- end -}}
{{- define "rag-api.selector" -}}
app.kubernetes.io/name: {{ include "rag-api.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}
{{- define "rag-api.image" -}}
{{- if .Values.image.digest -}}
{{ .Values.image.repository }}@{{ .Values.image.digest }}
{{- else -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end -}}
{{- end -}}
