"""Compatibility entry point for existing local Supabase launch scripts."""
from cadence.n8n.supabase import HOME, cli, deploy, main

__all__ = ["HOME", "deploy", "main"]

if __name__ == "__main__":
    cli()
