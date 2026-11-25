"""Bridge between Moshit and EffectCraft.

Like an export-mosh-reimport round trip in a compositor: comp/layer markers
whose comment starts with ``mosh:`` mark spans of an EffectCraft composition.
The bridge renders each span, runs Moshit's codec-domain mosh on it and puts
the result back as a new layer above the originals (which stay untouched).

* :mod:`.client`  -- runs EffectCraft engine commands through ``effectcraft-cli``
  against a saved project (``--project``) or the running app (``--bridge``).
* :mod:`.markers` -- the ``mosh:`` marker comment grammar and span resolution.
* :mod:`.bridge`  -- plan and run the round trip.
"""
