from django.apps import AppConfig


class SqlRunnerConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.sql_runner"
    verbose_name = "Isolated SQL Execution Engine"
