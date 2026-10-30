Exporters
=========

KiCad
-----

.. autofunction:: earthground.exporters.kicad.KicadExporter.__init__

.. autofunction:: earthground.exporters.kicad.KicadExporter.save

Standalone solder mask openings
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

Add openings to ``self.layout.solder_mask_openings`` to expose copper for a
thermal bump-up or another board feature independently of a component::

    from earthground.layout import BoundingBox, Layer, SolderMaskOpening

    self.layout.solder_mask_openings.append(
        SolderMaskOpening.rectangle(
            BoundingBox(x1=10, y1=12, x2=16, y2=18),
            layer=Layer.TOP,
        )
    )

Coordinates and dimensions are in millimeters in the owning layout's frame.
Use ``Layer.BOTTOM`` for the back side. For other polygon shapes, construct
``SolderMaskOpening(outline=(LayoutPoint(...), ...), layer=Layer.TOP)`` with
at least three points and non-zero area; the outline closes automatically.
Openings follow module placement, rotation, and bottom-side mirroring.

KiCad exports each opening as a filled polygon on ``F.Mask`` or ``B.Mask``.
The opening exposes existing copper; add any required copper separately with
tracks or zones. It creates no component, net, or solder paste aperture.

Layout YAML also accepts a ``solder_mask_openings`` section::

    solder_mask_openings:
      - layer: TOP
        outline:
          - {x: 10, y: 12}
          - {x: 16, y: 12}
          - {x: 16, y: 18}
          - {x: 10, y: 18}

``layer`` defaults to ``TOP``. An omitted section preserves existing openings;
an empty list clears them.

``stroke_width`` is an optional, non-negative border width in millimeters,
defaulting to zero. Interactive capture preserves this width so a filled shape
drawn with a border in KiCad retains the same mask geometry on export.
