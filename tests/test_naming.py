import pytest

from cadv.naming import NamingError, PartNumber, Rev, branch_suffix, marking_text


def test_parse_full():
    pn, rev = PartNumber.parse("FRZ-Z-03.r2")
    assert (pn.project, pn.node, pn.number, pn.vendor) == ("FRZ", "Z", 3, False)
    assert rev == Rev(2)
    assert pn.with_rev(rev) == "FRZ-Z-03.r2"


def test_branch_rev():
    pn, rev = PartNumber.parse("FRZ-X-01.r4-z1610")
    assert rev == Rev(4, "z1610") and str(rev) == "r4-z1610"
    assert marking_text(pn, rev) == "FRZ-X-01 r4-z1610"


def test_vendor_has_no_rev():
    pn, rev = PartNumber.parse("FRZ-X-P01")
    assert pn.vendor and rev is None and pn.id == "FRZ-X-P01"
    with pytest.raises(NamingError):
        PartNumber.parse("FRZ-X-P01.r1")


@pytest.mark.parametrize("bad", ["frz-z-01", "FRZ-Z-1", "F-Z-01", "FRZ-XYZ-01", "FRZ-Z-01.2"])
def test_bad(bad):
    with pytest.raises(NamingError):
        PartNumber.parse(bad)


def test_branch_suffix():
    assert branch_suffix("z1610") == "z1610"
    assert branch_suffix("feature/Z-1610") == "z1610"
