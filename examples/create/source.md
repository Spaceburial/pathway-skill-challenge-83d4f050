# Synthetic source fixture

Every statement below is invented solely for interface testing.

## receptor statement
Extracellular EGF binds the transmembrane EGFR at the plasma membrane.

## receptor-proximal statement
EGFR activates RAS in the cytoplasm.

## branch statement
RAS activates RAF in the cytoplasm.

## parallel branch statement
RAS activates PI3K in the cytoplasm as a parallel branch.
PI3K activates AKT in the cytoplasm.

## modification statement
RAF phosphorylates MEK in the cytoplasm.
MEK phosphorylates cytoplasmic ERK.

## feedback statement
Cytoplasmic ERK inhibits RAF by negative feedback.

## transport statement
ERK translocates from the cytoplasm to the nucleus as nuclear ERK.

## transcription statement
Nuclear ERK activates transcription of the MYC gene.

## coverage statement
The figure must preserve the explicit parallel modification branch and the negative feedback loop.
