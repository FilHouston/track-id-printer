Label, genre, key and year were selectable as track fields and shown in the
preview, but the `export.pdb` parser did not read them, so they stayed empty
on the receipt and `{label}` stayed empty in the QR link. The parser now reads
the label, genre and key tables and the year of the track row (no additional
reads over NFS) and the receipt uses them.
