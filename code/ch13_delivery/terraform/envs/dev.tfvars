environment            = "dev"
foundry_name           = "fdy-ragchat-dev-7f3a"
owner                  = "ai-platform-team"
min_replicas           = 0
active_chat_deployment = "chat-2026-08"
deployments = {
  "chat-2026-08" = { model = "gpt-5-mini", version = "2025-08-07", capacity = 50 }
  "embed"        = { model = "text-embedding-3-large", version = "1", capacity = 100 }
}
