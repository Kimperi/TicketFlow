from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from typing import ClassVar as _ClassVar, Iterable as _Iterable, Mapping as _Mapping, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class DemandeBlocage(_message.Message):
    __slots__ = ("evenement_id", "numero_place", "reservation_id", "duree_secondes")
    EVENEMENT_ID_FIELD_NUMBER: _ClassVar[int]
    NUMERO_PLACE_FIELD_NUMBER: _ClassVar[int]
    RESERVATION_ID_FIELD_NUMBER: _ClassVar[int]
    DUREE_SECONDES_FIELD_NUMBER: _ClassVar[int]
    evenement_id: str
    numero_place: int
    reservation_id: str
    duree_secondes: int
    def __init__(self, evenement_id: _Optional[str] = ..., numero_place: _Optional[int] = ..., reservation_id: _Optional[str] = ..., duree_secondes: _Optional[int] = ...) -> None: ...

class ResultatBlocage(_message.Message):
    __slots__ = ("place_id", "numero_place", "prix_centimes", "expire_a", "jeton_cloture")
    PLACE_ID_FIELD_NUMBER: _ClassVar[int]
    NUMERO_PLACE_FIELD_NUMBER: _ClassVar[int]
    PRIX_CENTIMES_FIELD_NUMBER: _ClassVar[int]
    EXPIRE_A_FIELD_NUMBER: _ClassVar[int]
    JETON_CLOTURE_FIELD_NUMBER: _ClassVar[int]
    place_id: str
    numero_place: int
    prix_centimes: int
    expire_a: str
    jeton_cloture: int
    def __init__(self, place_id: _Optional[str] = ..., numero_place: _Optional[int] = ..., prix_centimes: _Optional[int] = ..., expire_a: _Optional[str] = ..., jeton_cloture: _Optional[int] = ...) -> None: ...

class OperationPlace(_message.Message):
    __slots__ = ("evenement_id", "numero_place", "reservation_id")
    EVENEMENT_ID_FIELD_NUMBER: _ClassVar[int]
    NUMERO_PLACE_FIELD_NUMBER: _ClassVar[int]
    RESERVATION_ID_FIELD_NUMBER: _ClassVar[int]
    evenement_id: str
    numero_place: int
    reservation_id: str
    def __init__(self, evenement_id: _Optional[str] = ..., numero_place: _Optional[int] = ..., reservation_id: _Optional[str] = ...) -> None: ...

class Ack(_message.Message):
    __slots__ = ("ok", "statut")
    OK_FIELD_NUMBER: _ClassVar[int]
    STATUT_FIELD_NUMBER: _ClassVar[int]
    ok: bool
    statut: str
    def __init__(self, ok: bool = ..., statut: _Optional[str] = ...) -> None: ...

class EvenementId(_message.Message):
    __slots__ = ("evenement_id",)
    EVENEMENT_ID_FIELD_NUMBER: _ClassVar[int]
    evenement_id: str
    def __init__(self, evenement_id: _Optional[str] = ...) -> None: ...

class Place(_message.Message):
    __slots__ = ("numero", "statut")
    NUMERO_FIELD_NUMBER: _ClassVar[int]
    STATUT_FIELD_NUMBER: _ClassVar[int]
    numero: int
    statut: str
    def __init__(self, numero: _Optional[int] = ..., statut: _Optional[str] = ...) -> None: ...

class PlanPlaces(_message.Message):
    __slots__ = ("evenement_id", "places")
    EVENEMENT_ID_FIELD_NUMBER: _ClassVar[int]
    PLACES_FIELD_NUMBER: _ClassVar[int]
    evenement_id: str
    places: _containers.RepeatedCompositeFieldContainer[Place]
    def __init__(self, evenement_id: _Optional[str] = ..., places: _Optional[_Iterable[_Union[Place, _Mapping]]] = ...) -> None: ...
