from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from types import MappingProxyType

from app.core.config import Settings, get_settings
from app.core.exceptions import ModelRouteException
from app.llm.base import BaseModelProvider
from app.llm.providers.mock import MockProvider
from app.llm.providers.openai_compatible import OpenAICompatibleProvider
from app.llm.schemas import ModelRegistration, Operation, ResolvedTarget

OPERATIONS: tuple[Operation, ...] = ("chat", "stream_chat", "embedding")
PROTOCOLS = {"mock": "v1", "openai_compatible": "v1"}


@dataclass(frozen=True, slots=True)
class ProviderRegistration:
    provider_instance_id: str
    provider_type: str
    protocol_version: str
    adapter: BaseModelProvider = field(repr=False)
    endpoint_config: str | None = None
    enabled: bool = True


def _valid_id(value: str, limit: int) -> bool:
    return bool(value and value == value.strip() and value.isprintable() and len(value) <= limit)


def _configuration_error() -> ModelRouteException:
    return ModelRouteException(
        "MODEL_ROUTE_CONFIGURATION_ERROR", "Model route configuration is invalid", configuration=True,
    )


class ModelProviderRouter:
    def __init__(
        self,
        providers: Iterable[ProviderRegistration],
        models: Iterable[ModelRegistration],
        default_providers: Mapping[Operation, str],
        default_models: Mapping[tuple[str, Operation], str],
        *,
        version: str = "v1",
        disabled_operations: Iterable[Operation] = (),
    ):
        if version != "v1":
            raise _configuration_error()
        provider_index = {}
        for entry in providers:
            key = entry.provider_instance_id
            if (not _valid_id(key, 64) or key in provider_index
                    or PROTOCOLS.get(entry.provider_type) != entry.protocol_version):
                raise _configuration_error()
            provider_index[key] = entry
        model_index = {}
        for entry in models:
            key = (entry.provider_instance_id, entry.internal_model_id)
            if (key in model_index or entry.provider_instance_id not in provider_index
                    or not _valid_id(entry.internal_model_id, 128)
                    or not _valid_id(entry.upstream_model_id, 128)
                    or not entry.supported_operations
                    or not set(entry.supported_operations).issubset(OPERATIONS)
                    or entry.capability_version != "v1" or entry.parameter_policy_version != "v1"):
                raise _configuration_error()
            model_index[key] = entry
        self.providers = MappingProxyType(provider_index)
        self.models = MappingProxyType(model_index)
        self.default_providers = MappingProxyType(dict(default_providers))
        self.default_models = MappingProxyType(dict(default_models))
        self.disabled_operations = frozenset(disabled_operations)
        if (not self.disabled_operations.issubset(OPERATIONS)
                or not set(self.default_providers).issubset(OPERATIONS)):
            raise _configuration_error()
        for (provider_id, operation), model_id in self.default_models.items():
            provider_entry = self.providers.get(provider_id)
            model_entry = self.models.get((provider_id, model_id))
            if (operation not in OPERATIONS or provider_entry is None or not provider_entry.enabled
                    or model_entry is None or not model_entry.enabled
                    or operation not in model_entry.supported_operations):
                raise _configuration_error()
        for operation in OPERATIONS:
            if operation not in self.disabled_operations:
                provider_id = self.default_providers.get(operation)
                if (provider_id, operation) not in self.default_models:
                    raise _configuration_error()

    def resolve(
        self, operation: Operation, provider: str | None, model: str | None,
    ) -> tuple[ResolvedTarget, BaseModelProvider]:
        if operation in self.disabled_operations:
            raise ModelRouteException("MODEL_OPERATION_DISABLED", "Model operation is disabled", configuration=True)
        provider_id = self.default_providers.get(operation) if provider is None else provider
        provider_entry = self.providers.get(provider_id)
        if provider_entry is None or not provider_entry.enabled:
            if provider is None:
                raise _configuration_error()
            raise ModelRouteException(
                "MODEL_PROVIDER_NOT_FOUND" if provider_entry is None else "MODEL_PROVIDER_DISABLED",
                "Requested model provider is unavailable",
            )

        model_id = self.default_models.get((provider_id, operation)) if model is None else model
        model_entry = self.models.get((provider_id, model_id))
        if model_entry is None or not model_entry.enabled or operation not in model_entry.supported_operations:
            if model is None:
                raise _configuration_error()
            if model_entry is None:
                code = "MODEL_NOT_REGISTERED"
            elif not model_entry.enabled:
                code = "MODEL_DISABLED"
            else:
                code = "MODEL_CAPABILITY_UNSUPPORTED"
            raise ModelRouteException(code, "Requested model is unavailable for this operation")

        if provider is None:
            source = "default_pair" if model is None else "default_provider"
        else:
            source = "provider_default" if model is None else "explicit_pair"
        return ResolvedTarget(
            provider_id, provider_entry.provider_type, model_entry.internal_model_id,
            model_entry.upstream_model_id, operation, model_entry.capability_version,
            model_entry.parameter_policy_version, source,
        ), provider_entry.adapter


def build_default_provider_router(settings: Settings | None = None) -> ModelProviderRouter:
    settings = settings or get_settings()
    providers = (
        ProviderRegistration("mock", "mock", "v1", MockProvider()),
        ProviderRegistration(
            "openai_compatible", "openai_compatible", "v1",
            OpenAICompatibleProvider(settings=settings), endpoint_config="LLM_BASE_URL",
        ),
    )
    providers = tuple(replace(p, enabled=p.provider_instance_id not in settings.llm_disabled_providers)
                      for p in providers)
    provider_ids = {p.provider_instance_id for p in providers}
    if set(settings.llm_disabled_providers) - provider_ids or set(settings.llm_disabled_models) - provider_ids:
        raise _configuration_error()

    default_providers = {
        "chat": settings.default_llm_provider,
        "stream_chat": settings.default_llm_provider,
        "embedding": settings.default_embedding_provider,
    }
    legacy_models = {
        "chat": settings.default_llm_model,
        "stream_chat": settings.default_llm_model,
        "embedding": settings.default_embedding_model,
    }
    defaults = {}
    grouped = {}
    for operation, model_id in legacy_models.items():
        if operation in settings.llm_disabled_operations:
            continue
        provider_id = default_providers[operation]
        defaults[provider_id, operation] = model_id
        if _valid_id(model_id, 128):
            grouped.setdefault((provider_id, model_id), set()).add(operation)
    models = [
        ModelRegistration(provider_id, model_id, model_id, frozenset(operations))
        for (provider_id, model_id), operations in grouped.items()
    ]
    models.extend(settings.llm_additional_models)
    for provider_id, operation_models in settings.llm_provider_default_models.items():
        for operation, model_id in operation_models.items():
            key = (provider_id, operation)
            if key in defaults and defaults[key] != model_id:
                raise _configuration_error()
            defaults[key] = model_id
    disabled = {(provider, model) for provider, ids in settings.llm_disabled_models.items() for model in ids}
    if disabled - {(m.provider_instance_id, m.internal_model_id) for m in models}:
        raise _configuration_error()
    models = [replace(m, enabled=m.enabled and (m.provider_instance_id, m.internal_model_id) not in disabled)
              for m in models]
    return ModelProviderRouter(providers, models, default_providers, defaults,
                               version=settings.llm_registry_version,
                               disabled_operations=settings.llm_disabled_operations)
