from search_service.tokenizer import tokenize


def test_thai_and_english_are_split_into_searchable_words():
    assert "ลาป่วย" in tokenize("พนักงานลาป่วยได้กี่วัน")
    assert tokenize("Laptops, please") == tokenize("laptop please")
