import tempfile
import unittest
from pathlib import Path

from zlibrary_async_const import (
    MAX_AUTHOR_CHARS,
    MAX_TITLE_CHARS,
    all_authors,
    book_filename,
    free_stem,
    name_taken,
    shorten_title,
    strip_forbidden,
)


class StripTests(unittest.TestCase):
    def test_forbidden_characters_are_deleted_not_replaced(self):
        self.assertEqual(strip_forbidden('a<b>c"d/e\\f|g?h*i'), 'abcdefghi')

    def test_control_characters_and_edge_dots_are_dropped(self):
        self.assertEqual(strip_forbidden('书名\x00结尾。 '), '书名结尾。')
        self.assertEqual(strip_forbidden('书名 2.0. '), '书名 2.0')


class ShortenTests(unittest.TestCase):
    def test_titles_up_to_64_characters_are_kept_whole(self):
        title = '植' * 64

        self.assertEqual(len(shorten_title(title)), 64)
        self.assertEqual(shorten_title(title), title)

    def test_longer_titles_are_cut_with_an_ellipsis_inside_the_limit(self):
        cut = shorten_title('植' * 100)

        self.assertEqual(len(cut), 64)
        self.assertTrue(cut.endswith('…'))
        self.assertEqual(cut, '植' * 63 + '…')

    def test_length_counts_cjk_as_one_character(self):
        self.assertEqual(len(shorten_title('α' * 200)), 64)


class FilenameTests(unittest.TestCase):
    def test_site_convention_is_title_space_parenthesised_author(self):
        got = book_filename(
            '植物知道地球的奥秘（讲述植物进化故事的经典博物学著作。剖析了植物在地球历史中扮演的重要角色）',
            [{'author': '戴维·比尔林'}, {'author': '第二作者'}],
        )

        self.assertEqual(
            got,
            '植物知道地球的奥秘（讲述植物进化故事的经典博物学著作。剖析了植物在地球历史中扮演的重要角色） (戴维·比尔林)',
        )

    def test_plain_author_strings_are_accepted(self):
        self.assertEqual(book_filename('活着', ['余华']), '活着 (余华)')

    def test_missing_author_uses_the_placeholder(self):
        self.assertEqual(book_filename('活着', []), '活着 (Unknown)')
        self.assertEqual(book_filename('活着', None), '活着 (Unknown)')
        self.assertEqual(book_filename('活着', [{'author': '   '}]), '活着 (Unknown)')

    def test_forbidden_characters_are_removed_from_both_parts(self):
        self.assertEqual(book_filename('a/b:c', ['d|e?f']), 'abc (def)')

    def test_long_title_is_capped_and_the_author_still_fits(self):
        got = book_filename('经' * 100, ['余华'])

        self.assertEqual(got, '经' * 63 + '… (余华)')

    def test_formatting_an_already_formatted_name_changes_nothing(self):
        once = book_filename('活着', ['余华'])

        self.assertEqual(book_filename(once, []), once)

    def test_empty_title_falls_back_to_a_usable_stem(self):
        self.assertEqual(book_filename('', ['余华']), 'book (余华)')
        self.assertEqual(book_filename('', []), 'book (Unknown)')

    def test_title_already_ending_in_parentheses_is_not_appended_twice(self):
        self.assertEqual(book_filename('Death on the Nile (Agatha Christie)', []), 'Death on the Nile (Agatha Christie)')
        self.assertEqual(book_filename('活着 (Unknown)', []), '活着 (Unknown)')

    def test_a_known_author_still_appends_to_a_parenthesised_title(self):
        # 站点标题自己就以括号结尾（丛书名），有作者时仍要补上作者，不能被占位守卫挡住
        self.assertEqual(
            book_filename('萨勒姆的女巫(小经典系列)', ['阿瑟·米勒']),
            '萨勒姆的女巫(小经典系列) (阿瑟·米勒)',
        )


    def test_truncation_only_eats_the_title_never_the_author(self):
        # 实际踩过的坑：作者括号被 64 字截断切成 (Ge… 之后又被补成 (Unknown)
        name = 'Mysterious Creatures A Guide to Cryptozoology, 2 Volume Set (George M. Eberhart)'
        self.assertEqual(book_filename(name, []), name)

        long_case = book_filename('X' * 80 + ' (余华)', [])
        self.assertEqual(long_case, 'X' * 63 + '… (余华)')
        self.assertNotIn('Unknown', long_case)

    def test_author_that_carries_its_own_parenthesis_survives_a_second_pass(self):
        name = 'Creatures Thirty Years of Monsters (John Langan & Paul Tremblay (ed))'
        self.assertEqual(book_filename(name, ['John Langan & Paul Tremblay (ed)']), name)
        self.assertEqual(book_filename(name, []), name)

    def test_the_same_author_in_the_tail_is_not_stacked(self):
        self.assertEqual(book_filename('活着 (余华)', ['余华']), '活着 (余华)')
        self.assertEqual(book_filename('活着 (余华)', ['牛大春']), '活着 (余华) (牛大春)')


    def test_overlong_author_is_capped_at_32_characters(self):
        title = '现代生物化学与分子生物学仪器与设备'
        author = '雷东锋编著, (英)R.I. 弗雷谢尼, (英)G.N. 斯泰赛, (美)J.M. 奥尔贝奇著 , 章静波, 陈实平等译'
        got = book_filename(title, [author])
        inner = got[len(title) + 2:-1]

        self.assertEqual(len(inner), MAX_AUTHOR_CHARS)
        self.assertTrue(inner.endswith('…'))
        self.assertTrue(inner.startswith('雷东锋编著'))
        self.assertEqual(len(got), len(title) + MAX_AUTHOR_CHARS + 3)

    def test_long_title_and_long_author_both_stay_within_their_own_caps(self):
        got = book_filename('书' * 80, ['者' * 60])

        self.assertEqual(got, '书' * 63 + '… (' + '者' * 31 + '…)')
        self.assertLessEqual(len(got), MAX_TITLE_CHARS + MAX_AUTHOR_CHARS + 3)


class AuthorListTests(unittest.TestCase):
    def test_every_name_is_kept_in_the_site_order(self):
        self.assertEqual(all_authors(['余华', '牛大春']), ['余华', '牛大春'])

    def test_dict_shape_and_blank_entries_are_normalized(self):
        self.assertEqual(all_authors([{'author': '戴维·比尔林'}, {'author': '   '}, '第二人']), ['戴维·比尔林', '第二人'])

    def test_repeats_are_dropped_and_forbidden_characters_removed(self):
        self.assertEqual(all_authors(['a/b', 'a/b', '']), ['ab'])

    def test_no_authors_yields_an_empty_list(self):
        self.assertEqual(all_authors(None), [])
        self.assertEqual(all_authors([]), [])


class FreeStemTests(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)

    def test_the_exact_name_and_an_added_extension_both_count_as_taken(self):
        (self.dir / '书.pdf').write_bytes(b'x')
        self.assertTrue(name_taken(self.dir, '书'))
        self.assertFalse(name_taken(self.dir, '书', dotted=False))

    def test_glob_metacharacters_in_a_title_are_matched_literally(self):
        # 作者里的方括号是 glob 元字符，不转义就会误判占用
        stem = '猫语大辞典 ([日]今泉忠明)'
        self.assertFalse(name_taken(self.dir, stem))
        (self.dir / (stem + '.pdf')).write_bytes(b'x')
        self.assertTrue(name_taken(self.dir, stem))

    def test_each_stem_counts_from_one(self):
        (self.dir / 'a.pdf').write_bytes(b'x')
        (self.dir / 'b.pdf').write_bytes(b'x')
        self.assertEqual(free_stem(self.dir, 'a'), 'a_1')
        self.assertEqual(free_stem(self.dir, 'b'), 'b_1')
        self.assertEqual(free_stem(self.dir, 'c'), 'c')

    def test_ignore_lets_a_file_keep_its_own_numbered_name(self):
        # plain 名字被别的文件占着，而这本书自己已经是 a_1：改名要认出 "还是我自己"，不再抬号
        source = self.dir / 'a_1.pdf'
        source.write_bytes(b'x')
        (self.dir / 'a.pdf').write_bytes(b'other')
        self.assertEqual(free_stem(self.dir, 'a', '.pdf', ignore=source), 'a_1')


if __name__ == '__main__':
    unittest.main()
