from database import get_ngos


def find_matching_ngos(donation_location):
    ngos = get_ngos()

    matching = []

    for ngo in ngos:
        ngo_location = ngo[4]

        if ngo_location.strip().lower() == donation_location.strip().lower():
            matching.append(ngo)

    return matching