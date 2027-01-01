from dataclasses import dataclass


@dataclass(frozen=True)
class MaterializationOutcome:
    status: str
    final_location: str | None = None
    # On failure, which provider operation refused and the provider's error
    # code, so a refused bucket creation and a refused bucket policy differ.
    failed_operation: str | None = None
    provider_code: str | None = None


class CloudStorageRequiredExn(Exception):
    reason = "cloud_storage_required"

    def __init__(self, message: str | None = None):
        super().__init__(message or self.reason)


class CloudLocationMissingExn(CloudStorageRequiredExn):
    reason = "cloud_location_missing"


class CloudAnnouncementMissingExn(CloudStorageRequiredExn):
    reason = "announcement_missing"


class CloudCredentialsMissingExn(CloudStorageRequiredExn):
    reason = "cloud_credentials_missing"


class CloudMaterializationFailedExn(CloudStorageRequiredExn):
    reason = "cloud_materialization_failed"

    def __init__(self, failed_operation: str | None = None, provider_code: str | None = None):
        super().__init__()
        self.details = {
            key: value
            for key, value in (("failed_operation", failed_operation), ("provider_code", provider_code))
            if value is not None
        }


class CloudSignInRequiredExn(CloudStorageRequiredExn):
    """The provider refused this device's sign-in. Only the person can repair that, by signing in again."""

    reason = "cloud_sign_in_required"

    def __init__(self, provider_code: str):
        super().__init__()
        self.details = {"provider_code": provider_code}


class CloudSignInUnavailableExn(CloudStorageRequiredExn):
    """The provider's sign-in service couldn't be reached or failed. Trying again later may work."""

    reason = "cloud_sign_in_unavailable"

    def __init__(self, provider_code: str):
        super().__init__()
        self.details = {"provider_code": provider_code}


class CloudSetupIncompleteExn(CloudStorageRequiredExn):
    """An indexed berth (Dropbox) has no index yet; explicit setup creates it.

    Ordinary I/O refuses rather than create objects that the index, and so
    every teammate, would never see.
    """

    reason = "cloud_setup_incomplete"


class CloudUserActionRequiredExn(CloudStorageRequiredExn):
    reason = "cloud_user_action_required"


class CloudAllocationConflictExn(CloudStorageRequiredExn):
    reason = "cloud_allocation_conflict"


class CloudValidatorMissingExn(Exception):
    """A successful storage operation returned no usable concurrency token."""

    reason = "cloud_validator_missing"


class CloudBerthSourcePausedExn(CloudStorageRequiredExn):
    """The Manager holds an unresolved question about this berth's placement.

    Not a retry: the repair is a human decision, and the Hub refuses every
    ordinary provider operation on the berth until the Manager clears it.
    """

    reason = "berth_source_paused"


class CloudBerthSourceAmbiguousExn(CloudStorageRequiredExn):
    """More than one live allocation names this berth.

    Refused even when a choice was recorded earlier: an old decision is not
    permission to use a newly disputed allocation, and this state can arrive
    by any path that writes the shared database.
    """

    reason = "berth_source_ambiguous"


#: A download that reached the provider and got a definite "no such object".
DOWNLOAD_ABSENT = "absent"

#: A download that failed for any other reason. The object's existence is
#: unknown, so nothing above may read this as "not there".
DOWNLOAD_PROVIDER_FAILURE = "provider_failure"

#: A conditional upload definitely lost its compare-and-swap race.
UPLOAD_CAS_CONFLICT = "cas_conflict"
UPLOAD_NEVER_APPLIED = "never_applied"
UPLOAD_OUTCOME_UNKNOWN = "outcome_unknown"


@dataclass(frozen=True)
class CloudDownloadFailure:
    """Why a download failed, as the third element of a (ok, data, _) result.

    Cod Sync's emptiness and missing-predecessor logic rests on telling an
    absent object from a failed read, and only the adapter that made the
    request knows which one happened. Carrying the distinction in a value keeps
    the endpoint from guessing it back out of an error string.
    """

    kind: str
    detail: str

    @property
    def absent(self) -> bool:
        return self.kind == DOWNLOAD_ABSENT

    def __str__(self) -> str:
        return self.detail


def absent(detail: str) -> CloudDownloadFailure:
    return CloudDownloadFailure(DOWNLOAD_ABSENT, detail)


def provider_failure(detail: str) -> CloudDownloadFailure:
    return CloudDownloadFailure(DOWNLOAD_PROVIDER_FAILURE, detail)


@dataclass(frozen=True)
class CloudUploadFailure:
    """A structured failure from a provider upload."""

    kind: str
    detail: str

    @property
    def cas_conflict(self) -> bool:
        return self.kind == UPLOAD_CAS_CONFLICT

    @property
    def never_applied(self) -> bool:
        return self.kind == UPLOAD_NEVER_APPLIED

    @property
    def outcome_unknown(self) -> bool:
        return self.kind == UPLOAD_OUTCOME_UNKNOWN

    def __str__(self) -> str:
        return self.detail


def cas_conflict(detail: str) -> CloudUploadFailure:
    return CloudUploadFailure(UPLOAD_CAS_CONFLICT, detail)


def never_applied(detail: str) -> CloudUploadFailure:
    return CloudUploadFailure(UPLOAD_NEVER_APPLIED, detail)


def outcome_unknown(detail: str) -> CloudUploadFailure:
    return CloudUploadFailure(UPLOAD_OUTCOME_UNKNOWN, detail)
