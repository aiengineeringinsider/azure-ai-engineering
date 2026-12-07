environment            = "prod"
foundry_name           = "fdy-ragchat-prod-7f3a"
owner                  = "ai-platform-team"
min_replicas           = 2
active_chat_deployment = "chat-2026-08"
deployments = {
  # Blue-green for models: add the new deployment next to the old one, release the app
  # with CHAT_DEPLOYMENT pointing at it, and remove the old one after the rollback window.
  "chat-2026-08" = { model = "gpt-5-mini", version = "2025-08-07", capacity = 200 }
  "embed"        = { model = "text-embedding-3-large", version = "1", capacity = 300 }
}
