//! Which institution a study is from, by the submitter's name in the archive. `site/edition/institutions.csv` joins the spellings of one institution.
use std::collections::HashMap;
use std::sync::OnceLock;

const LIST: &str = include_str!("../../../edition/institutions.csv");

/// The institution, in small letters, for a name as an edition writes it. A name that is not in the list stands for itself.
/// Empty for no name, and for one that says nothing about who made the data, such as a program or a sequencing service.
pub fn of(name: &str) -> String {
    static JOINED: OnceLock<HashMap<String, String>> = OnceLock::new();
    let name = name.trim().to_lowercase();
    let joined = JOINED.get_or_init(|| LIST.lines().skip(1).map(|line| {
        let [name, institution] = <[String; 2]>::try_from(cells(line)).expect("two cells in a line");
        (name.trim().to_lowercase(), institution.to_lowercase())
    }).collect());
    joined.get(&name).cloned().unwrap_or(name)
}

fn cells(line: &str) -> Vec<String> {
    let (mut cells, mut quoted) = (vec![String::new()], false);
    for c in line.chars() {
        match c {
            '"' => quoted = !quoted,
            ',' if !quoted => cells.push(String::new()),
            c => cells.last_mut().expect("there is one").push(c),
        }
    }
    cells
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn spellings_of_one_institution_are_one() {
        assert_eq!(of("USDA-ARS-BARC"), of("United States Department of Agriculture"));
        assert_eq!(of("The University of Iowa"), of("University of Iowa"));
        assert_eq!(of("Institute for Environmental Genomics"), of("University of Oklahoma"));
        assert_ne!(of("University of Massachusetts Medical School"), of("University of Massachusetts"));
        assert_ne!(of("Conicet - UNAM"), of("UNAM"));
        assert_eq!(of("A New Institute, Nowhere"), "a new institute, nowhere");
        assert_eq!((of(""), of("Mothur"), of("Illumina")), Default::default());
    }

    #[test]
    fn the_list_leads_to_institutions_and_not_to_other_spellings() {
        for line in LIST.lines().skip(1) {
            let [name, institution] = <[String; 2]>::try_from(cells(line)).unwrap();
            assert!(!name.is_empty(), "{line}");
            assert_eq!(of(&institution), institution.to_lowercase(), "{line}");
        }
    }
}
