{{/* Étiquettes communes (recommandations Kubernetes). */}}
{{- define "ticketflow.etiquettes" -}}
app.kubernetes.io/name: {{ .nom }}
app.kubernetes.io/part-of: ticketflow
app.kubernetes.io/instance: {{ .racine.Release.Name }}
app.kubernetes.io/managed-by: {{ .racine.Release.Service }}
helm.sh/chart: {{ printf "%s-%s" .racine.Chart.Name .racine.Chart.Version }}
{{- end }}

{{- define "ticketflow.selecteur" -}}
app.kubernetes.io/name: {{ .nom }}
app.kubernetes.io/instance: {{ .racine.Release.Name }}
{{- end }}

{{/* Image d'un service applicatif : <registre><prefixe><nom>:<tag>. */}}
{{- define "ticketflow.image" -}}
{{- $i := .racine.Values.image -}}
{{- printf "%s%s%s:%s" $i.registre $i.prefixe .nom $i.tag -}}
{{- end }}

{{/* Nom du Secret qui porte tous les mots de passe. */}}
{{- define "ticketflow.secret" -}}
{{- .Values.secrets.existant | default "ticketflow-secrets" -}}
{{- end }}

{{/* Classe de stockage optionnelle pour un volumeClaimTemplate / PVC. */}}
{{- define "ticketflow.classeStockage" -}}
{{- with .Values.stockage.classe }}
storageClassName: {{ . }}
{{- end }}
{{- end }}

{{/* Contexte de sécurité des conteneurs : rien de superflu (cours V.1). */}}
{{- define "ticketflow.securiteConteneur" -}}
allowPrivilegeEscalation: false
capabilities:
  drop: [ALL]
{{- end }}
