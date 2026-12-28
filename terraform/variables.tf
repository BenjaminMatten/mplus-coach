variable "project_id" {
  description = "Google Cloud project ID for deploying mplus-coach."
  type        = string
}

variable "region" {
  description = "Primary Google Cloud region (e.g. us-central1 or europe-west3)."
  type        = string
  default     = "us-central1"
}

variable "service_name" {
  description = "Cloud Run service name and resource prefix."
  type        = string
  default     = "mplus-coach"
}

variable "container_image" {
  description = "Full Artifact Registry container image URI for mplus-coach."
  type        = string
}

variable "fast_model" {
  description = "Gemini model ID used for routing, ingestion, and parallel log analysis."
  type        = string
  default     = "gemini-2.5-flash"
}

variable "reasoning_model" {
  description = "Gemini model ID used for coaching synthesis and quality critique."
  type        = string
  default     = "gemini-2.5-pro"
}

variable "model_armor_template" {
  description = "Optional Model Armor template resource name for prompt sanitization."
  type        = string
  default     = ""
}

variable "agent_engine_id" {
  description = "Optional Vertex AI Agent Engine ID for managed sessions and Memory Bank."
  type        = string
  default     = ""
}
