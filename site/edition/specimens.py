"""Which records are of the same specimen, so that it counts once however many records it has.

A record belongs to the iNaturalist or Mushroom Observer observation it is filed under, or else to the one its record number names
("iNat130176619" on a copy of a GenBank record). A Mushroom Observer observation that is linked to an iNaturalist one is the same
collection posted on both sites, and goes by the iNaturalist one if that has a sequence here. A GenBank type goes with MycoMap's
record of the same accession. A record that names none of these stands alone.

Observations are validated, not sequences: one validated sequence of a specimen makes all of its sequences validated."""

import os

NAMED = r"""coalesce('inat:' || nullif(regexp_extract(record_number, '(?i).*iNat(?:uralist)?\s*#?\s*(\d+)', 1), ''),
    'mo:' || nullif(regexp_extract(record_number, '(?i).*MO-?([1-9]\d{2,6})(?:\D|$)', 1), ''))"""


def specimens(con, vouchers, types=True):
    """Makes the table `specimens`: id, specimen and validated, for every record in the voucher files. Without `types`, only for MycoMap's own."""
    links = f"{vouchers}/linked_observations.csv"  # from linked_observations.py
    if not os.path.exists(links):
        raise SystemExit(f"{links} is missing. Without it, a specimen posted on two sites would count twice.")
    con.execute(f"""create or replace table specimens as
        with own as (
            select mm_id as id, genbank_accession as accession, validation = 'verified' or on_validated_record = 'yes' and validation <> 'rejected' as good,
                   case when regexp_matches(coalesce(observation, ''), '^(inat|mo):') then observation else coalesce({NAMED}, nullif(observation, ''), mm_id) end as key
              from '{vouchers}/voucher_sequences.parquet'),
        twins as (
            select 'mo:' || mo as key, 'inat:' || min(inat) as twin from read_csv('{links}') where 'inat:' || inat in (select key from own) group by mo),
        joined as (select id, accession, good, coalesce(twin, key) as specimen from own left join twins using (key)),
        copies as (select split_part(accession, '.', 1) as id, min(specimen) as specimen from joined where accession <> '' group by all)
        select id, specimen, coalesce(bool_or(good) over (partition by specimen), false) as validated from joined""" + (f"""
        union all
        select accession, coalesce(specimen, accession), false from (select distinct accession from '{vouchers}/type_sequences.parquet') t left join copies c on c.id = t.accession""" if types else ""))
